import * as cdk from 'aws-cdk-lib/core';
import * as apigw from 'aws-cdk-lib/aws-apigateway';
import * as apigwv2 from 'aws-cdk-lib/aws-apigatewayv2';
import { HttpIamAuthorizer } from 'aws-cdk-lib/aws-apigatewayv2-authorizers';
import { HttpLambdaIntegration } from 'aws-cdk-lib/aws-apigatewayv2-integrations';
import * as iam from 'aws-cdk-lib/aws-iam';
import * as lambda from 'aws-cdk-lib/aws-lambda';
import * as logs from 'aws-cdk-lib/aws-logs';
import { Construct } from 'constructs';
import { CHAT_MODEL_ID, EMBEDDING_MODEL_ID, grantModels } from './bedrock';
import { AppDatabase, Database } from './database';
import { ExpressDatabase } from './express-database';
import { Guardrail } from './guardrail';
import { DEMO_ENVIRONMENT, DEMO_SITE, DEMO_THROTTLE, PublicDemo } from './public-demo';
import { pythonAppCode } from './python-asset';
import { DocumentStore } from './storage';

export interface DocqaStackProps extends cdk.StackProps {
  /** Deployment stage, for example dev. Used in names and the STAGE variable. Only prod keeps its data when deleted. */
  readonly stage: string;
  /** "standard" makes the database here. "express" uses the one that an account on AWS's Free plan is limited to. */
  readonly database?: 'standard' | 'express';
  /** A page for everyone, with answers from Google's free Gemini API instead of Bedrock. See public-demo.ts. */
  readonly publicDemo?: boolean;
}

/** The FastAPI app on an arm64 Lambda behind an API Gateway HTTP API, its Aurora database, and the documents bucket. */
export class DocqaStack extends cdk.Stack {
  /** Named here because CDK would otherwise ask AWS and save the answer, with the account number, in cdk.context.json. */
  override get availabilityZones(): string[] {
    return ['a', 'b'].map((zone) => this.region + zone);
  }

  constructor(scope: Construct, id: string, props: DocqaStackProps) {
    super(scope, id, props);
    const { stage, publicDemo = false } = props;
    const runtime = lambda.Runtime.PYTHON_3_13; // keep in step with PYTHON_VERSION in scripts/build_lambda.py
    const keepData = stage === 'prod';

    const documents = new DocumentStore(this, 'DocumentStore', { keepData });
    const database: AppDatabase =
      props.database === 'express'
        ? new ExpressDatabase(this, 'Database', { stage })
        : new Database(this, 'Database', { keepData });
    const guardrail = new Guardrail(this, 'Guardrail', { stage });

    // Our own log group, so retention is set; logs of a dev stack go with the stack.
    const fnLogs = new logs.LogGroup(this, 'ApiFunctionLogs', {
      retention: logs.RetentionDays.ONE_MONTH,
      removalPolicy: cdk.RemovalPolicy.DESTROY,
    });

    // A role with only what the function needs: its log group, this database, two models and the guardrail. No managed
    // policies, and no access to the documents bucket: answering never reads the PDFs. The public demo gets no models
    // here, so whatever happens on its page, it can't spend anything on Bedrock.
    const role = new iam.Role(this, 'ApiFunctionRole', {
      assumedBy: new iam.ServicePrincipal('lambda.amazonaws.com'),
      description: `docqa ${stage} API function`,
    });
    fnLogs.grantWrite(role); // logs:CreateLogStream and logs:PutLogEvents on this log group only
    database.grantDataApiAccess(role);
    if (!publicDemo) {
      grantModels(role);
      guardrail.grantApply(role);
    }

    const fn = new lambda.Function(this, 'ApiFunction', {
      runtime,
      architecture: lambda.Architecture.ARM_64,
      handler: 'app.handler.handler',
      code: pythonAppCode(runtime, publicDemo),
      // Lambda's CPU grows with its memory, and loading LangChain on the first question is CPU work. 1769 MB is one whole
      // CPU. The demo takes it because its first visitor may wait for the database as well.
      memorySize: publicDemo ? 1769 : 1024,
      timeout: cdk.Duration.seconds(29), // just under the HTTP API's 30-second integration limit
      role,
      logGroup: fnLogs,
      loggingFormat: lambda.LoggingFormat.JSON,
      applicationLogLevelV2: lambda.ApplicationLogLevel.INFO, // Lambda drops the app's info lines without this
      environment: {
        STAGE: stage,
        DB_CLUSTER_ARN: database.clusterArn,
        DB_SECRET_ARN: database.secretArn, // where the login is, not the login itself
        DB_NAME: Database.NAME,
        ...(publicDemo
          ? DEMO_ENVIRONMENT
          : {
              CHAT_MODEL_ID,
              EMBEDDING_MODEL_ID,
              GUARDRAIL_ID: guardrail.id,
              GUARDRAIL_VERSION: guardrail.version,
            }),
      },
      description: `docqa ${stage}: FastAPI on Lambda through Mangum`,
    });
    cdk.Validations.of(fn).acknowledge({
      id: 'AwsSolutions-L1',
      reason: 'Python 3.13 matches the interpreter used locally and in CI; move up when they do (see DECISIONS.md).',
    });

    const api = new apigwv2.HttpApi(this, 'HttpApi', {
      apiName: `docqa-${stage}`,
      description: 'Document Q&A API',
      createDefaultStage: false, // the stage below adds throttling and access logs
      ...(publicDemo && {
        corsPreflight: {
          allowOrigins: [DEMO_SITE],
          allowMethods: [apigwv2.CorsHttpMethod.POST],
          allowHeaders: ['content-type'],
          exposeHeaders: ['retry-after'], // the page waits that long while the database wakes up
          maxAge: cdk.Duration.days(1),
        },
      }),
    });
    const integration = new HttpLambdaIntegration('ApiIntegration', fn);
    const open = api.addRoutes({ path: '/health', methods: [apigwv2.HttpMethod.GET], integration });
    for (const route of open) {
      cdk.Validations.of(route).acknowledge({
        id: 'AwsSolutions-APIG4',
        reason: '/health is public on purpose: it returns a fixed reply and touches neither the database nor a model.',
      });
    }
    // Everything that costs money per call takes only requests signed with AWS credentials from this account, until
    // Cognito sign-in replaces it on build day 15. /health/db is here because each call wakes Aurora up.
    const authorizer = new HttpIamAuthorizer();
    api.addRoutes({ path: '/health/db', methods: [apigwv2.HttpMethod.GET], integration, authorizer });
    if (publicDemo) {
      const page = api.addRoutes({ path: '/', methods: [apigwv2.HttpMethod.GET], integration });
      const ask = api.addRoutes({ path: '/ask', methods: [apigwv2.HttpMethod.POST], integration });
      for (const route of [...page, ...ask]) {
        cdk.Validations.of(route).acknowledge({
          id: 'AwsSolutions-APIG4',
          reason: 'The demo is for everyone in India. The app checks the country and counts the questions (entries 35 and 36).',
        });
      }
    } else {
      api.addRoutes({ path: '/ask', methods: [apigwv2.HttpMethod.POST], integration, authorizer });
    }

    const accessLogs = new logs.LogGroup(this, 'ApiAccessLogs', {
      retention: logs.RetentionDays.ONE_MONTH,
      removalPolicy: cdk.RemovalPolicy.DESTROY,
    });
    const apiStage = new apigwv2.HttpStage(this, 'DefaultStage', {
      httpApi: api,
      autoDeploy: true,
      // A cost guard: nobody can push more than this through to Lambda and Bedrock.
      throttle: publicDemo ? DEMO_THROTTLE : { rateLimit: 10, burstLimit: 20 },
      accessLogSettings: {
        destination: new apigwv2.LogGroupLogDestination(accessLogs),
        format: apigw.AccessLogFormat.custom(
          JSON.stringify({
            requestId: '$context.requestId',
            ...(publicDemo ? {} : { ip: '$context.identity.sourceIp' }), // strangers' addresses aren't kept
            time: '$context.requestTime',
            method: '$context.httpMethod',
            route: '$context.routeKey',
            status: '$context.status',
            latencyMs: '$context.responseLatency',
            integrationLatencyMs: '$context.integrationLatency',
            integrationError: '$context.integrationErrorMessage',
          }),
        ),
      },
    });

    if (publicDemo) new PublicDemo(this, 'PublicDemo', { stage, fn, url: apiStage.url });

    // scripts/aws_env.py reads these by name.
    new cdk.CfnOutput(this, 'ApiUrl', { value: apiStage.url, description: 'Base URL; try <ApiUrl>health' });
    new cdk.CfnOutput(this, 'DbClusterArn', { value: database.clusterArn });
    new cdk.CfnOutput(this, 'DbSecretArn', { value: database.secretArn, description: 'Where the login is kept' });
    new cdk.CfnOutput(this, 'DocumentsBucket', { value: documents.bucket.bucketName });
    new cdk.CfnOutput(this, 'GuardrailId', { value: guardrail.id });
    new cdk.CfnOutput(this, 'GuardrailVersion', { value: guardrail.version });
  }
}
