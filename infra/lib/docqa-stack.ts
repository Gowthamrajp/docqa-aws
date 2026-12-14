import * as cdk from 'aws-cdk-lib/core';
import * as apigw from 'aws-cdk-lib/aws-apigateway';
import * as apigwv2 from 'aws-cdk-lib/aws-apigatewayv2';
import { HttpLambdaIntegration } from 'aws-cdk-lib/aws-apigatewayv2-integrations';
import * as iam from 'aws-cdk-lib/aws-iam';
import * as lambda from 'aws-cdk-lib/aws-lambda';
import * as logs from 'aws-cdk-lib/aws-logs';
import { Construct } from 'constructs';
import { pythonAppCode } from './python-asset';

export interface DocqaStackProps extends cdk.StackProps {
  /** Deployment stage, for example dev. Used in names and the STAGE variable. */
  readonly stage: string;
}

/** Day 1: the FastAPI app on an arm64 Lambda behind an API Gateway HTTP API, with GET /health. */
export class DocqaStack extends cdk.Stack {
  constructor(scope: Construct, id: string, props: DocqaStackProps) {
    super(scope, id, props);
    const { stage } = props;
    const runtime = lambda.Runtime.PYTHON_3_13; // keep in step with PYTHON_VERSION in scripts/build_lambda.py

    // Our own log group, so retention is set; logs of a dev stack go with the stack.
    const fnLogs = new logs.LogGroup(this, 'ApiFunctionLogs', {
      retention: logs.RetentionDays.ONE_MONTH,
      removalPolicy: cdk.RemovalPolicy.DESTROY,
    });

    // A role with only what the function needs today: write to its own log group. No managed policies.
    const role = new iam.Role(this, 'ApiFunctionRole', {
      assumedBy: new iam.ServicePrincipal('lambda.amazonaws.com'),
      description: `docqa ${stage} API function`,
    });
    fnLogs.grantWrite(role); // logs:CreateLogStream and logs:PutLogEvents on this log group only

    const fn = new lambda.Function(this, 'ApiFunction', {
      runtime,
      architecture: lambda.Architecture.ARM_64,
      handler: 'app.handler.handler',
      code: pythonAppCode(runtime),
      memorySize: 512,
      timeout: cdk.Duration.seconds(25), // under the HTTP API's 30-second integration limit
      role,
      logGroup: fnLogs,
      environment: { STAGE: stage },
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
    });
    const routes = api.addRoutes({
      path: '/health',
      methods: [apigwv2.HttpMethod.GET],
      integration: new HttpLambdaIntegration('ApiIntegration', fn),
    });
    for (const route of routes) {
      cdk.Validations.of(route).acknowledge({
        id: 'AwsSolutions-APIG4',
        reason: '/health is public on purpose. The Cognito JWT authorizer guards /ask and /ingest from build day 15.',
      });
    }

    const accessLogs = new logs.LogGroup(this, 'ApiAccessLogs', {
      retention: logs.RetentionDays.ONE_MONTH,
      removalPolicy: cdk.RemovalPolicy.DESTROY,
    });
    const apiStage = new apigwv2.HttpStage(this, 'DefaultStage', {
      httpApi: api,
      autoDeploy: true,
      // A cost guard: a stranger can't push more than this through to Lambda (and, later, Bedrock).
      throttle: { rateLimit: 10, burstLimit: 20 },
      accessLogSettings: {
        destination: new apigwv2.LogGroupLogDestination(accessLogs),
        format: apigw.AccessLogFormat.custom(
          JSON.stringify({
            requestId: '$context.requestId',
            ip: '$context.identity.sourceIp',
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

    new cdk.CfnOutput(this, 'ApiUrl', { value: apiStage.url, description: 'Base URL; try <ApiUrl>health' });
  }
}
