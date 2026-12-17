import * as fs from 'node:fs';
import * as path from 'node:path';
import * as cdk from 'aws-cdk-lib/core';
import * as s3 from 'aws-cdk-lib/aws-s3';
import { Match, Template } from 'aws-cdk-lib/assertions';
import { CHAT_MODEL_ID, EMBEDDING_MODEL_ID, JUDGE_MODEL_ID } from '../lib/bedrock';
import { configureApp, REGION } from '../lib/docqa-app';
import { Guardrail } from '../lib/guardrail';
import { COUNTRIES } from '../lib/public-demo';
import { REPO_ROOT } from '../lib/python-asset';

// The flags in cdk.json change what is made, so load them as the CDK command does. Otherwise these tests would check a
// slightly different stack from the one that deploys.
const { context: flags } = JSON.parse(fs.readFileSync(path.join(REPO_ROOT, 'infra', 'cdk.json'), 'utf8'));

// Skip bundling (no pip download in unit tests); the asset hash comes from the source files anyway.
function newApp(context: Record<string, unknown> = {}): cdk.App {
  return new cdk.App({ context: { ...flags, 'aws:cdk:bundling-stacks': [], ...context } });
}

describe('docqa stack', () => {
  const app = newApp();
  const stack = configureApp(app);
  const template = Template.fromStack(stack);

  test('is named after the stage', () => {
    expect(stack.stackName).toBe('docqa-dev');
  });

  describe('when signed in to AWS with another default region', () => {
    const before = { ...process.env };
    afterEach(() => {
      process.env = before;
    });

    test('still goes to Mumbai, and asks AWS nothing that would write the account number into the repo', () => {
      process.env = { ...before, CDK_DEFAULT_ACCOUNT: '1'.repeat(12), CDK_DEFAULT_REGION: 'us-east-1' };
      const signedIn = newApp();
      expect(configureApp(signedIn).region).toBe(REGION);
      // CDK saves the answers to its lookups in cdk.context.json, under the account number.
      expect(signedIn.synth().manifest.missing ?? []).toEqual([]);
    });
  });

  test('runs the FastAPI app on an arm64 Python 3.13 Lambda', () => {
    template.hasResourceProperties('AWS::Lambda::Function', {
      Runtime: 'python3.13',
      Architectures: ['arm64'],
      Handler: 'app.handler.handler',
      Timeout: 29,
      Environment: {
        Variables: Match.objectLike({ STAGE: 'dev', DB_NAME: 'docqa', CHAT_MODEL_ID, EMBEDDING_MODEL_ID }),
      },
      LoggingConfig: Match.objectLike({ LogFormat: 'JSON', ApplicationLogLevel: 'INFO' }),
    });
  });

  test('uses the same models as the Python defaults, which ingestion from a laptop runs on', () => {
    const settings = fs.readFileSync(path.join(REPO_ROOT, 'app', 'settings.py'), 'utf8');
    expect(settings).toContain(`chat_model_id: str = "${CHAT_MODEL_ID}"`);
    expect(settings).toContain(`embedding_model_id: str = "${EMBEDDING_MODEL_ID}"`);
  });

  test('leaves only /health open; every route that costs money needs a signed request', () => {
    const routes = Object.values(template.findResources('AWS::ApiGatewayV2::Route')).map((route) => [
      route.Properties.RouteKey,
      route.Properties.AuthorizationType,
    ]);
    expect(Object.fromEntries(routes)).toEqual({
      'GET /health': 'NONE',
      'GET /health/db': 'AWS_IAM',
      'POST /ask': 'AWS_IAM',
    });
  });

  test('throttles the default stage and writes access logs', () => {
    template.hasResourceProperties('AWS::ApiGatewayV2::Stage', {
      StageName: '$default',
      AutoDeploy: true,
      DefaultRouteSettings: { ThrottlingRateLimit: 10, ThrottlingBurstLimit: 20 },
      AccessLogSettings: Match.objectLike({ DestinationArn: Match.anyValue() }),
    });
  });

  test('lets the function reach one database, one secret and two models, and nothing by wildcard', () => {
    const policies = Object.values(template.findResources('AWS::IAM::Policy'));
    expect(policies).toHaveLength(1);
    const statements: { Action: string | string[]; Resource: unknown; Condition?: unknown }[] =
      policies[0].Properties.PolicyDocument.Statement;
    const services = new Set(statements.flatMap((s) => [s.Action].flat()).map((action) => action.split(':')[0]));
    expect([...services].sort()).toEqual(['bedrock', 'logs', 'rds-data', 'secretsmanager']);
    expect(JSON.stringify(statements)).not.toContain('*');

    const models = statements.filter((s) => s.Action === 'bedrock:InvokeModel');
    expect(models).toHaveLength(4);
    expect(JSON.stringify(statements)).not.toContain(JUDGE_MODEL_ID);
    // The bare model may be called only through the global profile, so its own quota and price always apply.
    const bare = models.filter((s) => JSON.stringify(s.Resource).includes('foundation-model/anthropic.'));
    expect(bare).toHaveLength(2);
    for (const statement of bare) {
      expect(JSON.stringify(statement.Condition)).toContain('bedrock:InferenceProfileArn');
    }
  });

  test('gives the function role no managed policies', () => {
    template.hasResourceProperties('AWS::IAM::Role', {
      AssumeRolePolicyDocument: Match.objectLike({
        Statement: [Match.objectLike({ Principal: { Service: 'lambda.amazonaws.com' } })],
      }),
      ManagedPolicyArns: Match.absent(),
    });
  });

  test('keeps logs for a month', () => {
    template.allResourcesProperties('AWS::Logs::LogGroup', { RetentionInDays: 30 });
  });

  test('tags resources with project and stage', () => {
    template.hasResourceProperties('AWS::Lambda::Function', {
      Tags: Match.arrayWith([
        { Key: 'project', Value: 'docqa' },
        { Key: 'stage', Value: 'dev' },
      ]),
    });
  });

  test('passes cdk-nag AwsSolutions checks (synth throws on any unacknowledged finding)', () => {
    expect(() => app.synth()).not.toThrow();
  });

  test('would fail that check if someone added a careless resource', () => {
    const other = newApp();
    new s3.Bucket(configureApp(other), 'Careless');
    expect(() => other.synth()).toThrow();
  });
});

describe('guardrail', () => {
  const template = Template.fromStack(configureApp(newApp()));

  test('looks for attacks in the question and for answers without support', () => {
    template.hasResourceProperties('AWS::Bedrock::Guardrail', {
      ContentPolicyConfig: {
        FiltersConfig: Match.arrayWith([{ Type: 'PROMPT_ATTACK', InputStrength: 'HIGH', OutputStrength: 'NONE' }]),
      },
      ContextualGroundingPolicyConfig: { FiltersConfig: Match.arrayWith([{ Type: 'GROUNDING', Threshold: 0.7 }]) },
    });
  });

  test('is the one the function uses, at a fixed version, and the function may call it', () => {
    const [id] = Object.keys(template.findResources('AWS::Bedrock::Guardrail'));
    const [version] = Object.keys(template.findResources('AWS::Bedrock::GuardrailVersion'));
    template.hasResourceProperties('AWS::Lambda::Function', {
      Environment: {
        Variables: Match.objectLike({
          GUARDRAIL_ID: { 'Fn::GetAtt': [id, 'GuardrailId'] },
          GUARDRAIL_VERSION: { 'Fn::GetAtt': [version, 'Version'] },
        }),
      },
    });
    template.hasResourceProperties('AWS::IAM::Policy', {
      PolicyDocument: Match.objectLike({
        Statement: Match.arrayWith([
          Match.objectLike({
            Action: 'bedrock:ApplyGuardrail',
            Resource: { 'Fn::GetAtt': [id, 'GuardrailArn'] },
          }),
        ]),
      }),
    });
  });
});

describe('changing the guardrail settings', () => {
  const versionOf = (description: string) => {
    const stack = new cdk.Stack(newApp(), 'test');
    new Guardrail(stack, 'Guardrail', { stage: 'dev', settings: { description } });
    return Object.keys(Template.fromStack(stack).findResources('AWS::Bedrock::GuardrailVersion'))[0];
  };

  test('makes a new version, or the function would keep using the old settings', () => {
    expect(versionOf('a')).toBe(versionOf('a'));
    expect(versionOf('a')).not.toBe(versionOf('b'));
  });
});

describe('the roles for GitHub Actions', () => {
  const app = newApp({ github: 'someone/docqa' });
  configureApp(app);
  const template = Template.fromStack(app.node.findChild('docqa-github') as cdk.Stack);
  const trust = (logicalId: string) => {
    const [role] = Object.entries(template.findResources('AWS::IAM::Role')).filter(([id]) => id.startsWith(logicalId));
    return role[1].Properties.AssumeRolePolicyDocument.Statement[0].Condition;
  };
  const allowed = (logicalId: string) => {
    const policies = Object.entries(template.findResources('AWS::IAM::Policy'));
    const [, policy] = policies.find(([id]) => id.startsWith(logicalId))!;
    return JSON.stringify(policy.Properties.PolicyDocument.Statement);
  };

  test('only exist when a repository is named', () => {
    const plain = newApp();
    configureApp(plain);
    expect(plain.node.tryFindChild('docqa-github')).toBeUndefined();
  });

  test('trust one repository and one environment each, with no patterns', () => {
    const issuer = 'token.actions.githubusercontent.com';
    for (const [role, environment] of [['CheckRole', 'dev-check'], ['DeployRole', 'dev']]) {
      expect(trust(role)).toEqual({
        StringEquals: {
          [`${issuer}:aud`]: 'sts.amazonaws.com',
          [`${issuer}:sub`]: `repo:someone/docqa:environment:${environment}`,
        },
      });
    }
  });

  test('keep the job without approval away from deploying', () => {
    // Not even CDK's lookup role: it can read every file in the account.
    expect(allowed('CheckRole')).not.toContain('sts:AssumeRole');
    expect(allowed('CheckRole')).toContain('stack/docqa-dev/*');
    expect(allowed('CheckRole')).toContain('bedrock:ApplyGuardrail');
    expect(allowed('CheckRole')).toContain(JUDGE_MODEL_ID);
    expect(allowed('DeployRole')).toContain('cdk-hnb659fds-deploy');
    expect(allowed('DeployRole')).not.toContain('bedrock');
  });

  test('take the ID numbers that GitHub puts in the tokens of newer repositories', () => {
    const newer = newApp({ github: 'someone@12/docqa@345' });
    configureApp(newer);
    const roles = Template.fromStack(newer.node.findChild('docqa-github') as cdk.Stack).findResources('AWS::IAM::Role');
    expect(JSON.stringify(roles)).toContain('"repo:someone@12/docqa@345:environment:dev"');
  });

  test('pass cdk-nag, and refuse something that is not one repository', () => {
    expect(() => app.synth()).not.toThrow();
    for (const github of ['someone/*', 'someone', 'someone@12/docqa', 'a/b:ref:x']) {
      expect(() => configureApp(newApp({ github }))).toThrow(/owner\/name/);
    }
  });
});

describe('database', () => {
  const template = Template.fromStack(configureApp(newApp()));

  test('pauses when idle, has a ceiling, and speaks the Data API', () => {
    template.hasResourceProperties('AWS::RDS::DBCluster', {
      Engine: 'aurora-postgresql',
      ServerlessV2ScalingConfiguration: { MinCapacity: 0, MaxCapacity: 2, SecondsUntilAutoPause: 300 },
      EnableHttpEndpoint: true,
      StorageEncrypted: true,
      ManageMasterUserPassword: true,
    });
    template.resourceCountIs('AWS::RDS::DBInstance', 1);
  });

  test('runs a version whose pgvector can search with a filter (0.8, from 16.8 and 17.4)', () => {
    const [cluster] = Object.values(template.findResources('AWS::RDS::DBCluster'));
    const [major, minor] = cluster.Properties.EngineVersion.split('.').map(Number);
    expect(major > 17 || (major === 17 && minor >= 4) || (major === 16 && minor >= 8)).toBe(true);
  });

  test('cannot be reached over the network, and nothing here bills by the hour', () => {
    for (const type of ['InternetGateway', 'NatGateway', 'EIP', 'VPCEndpoint', 'SecurityGroupIngress']) {
      template.resourceCountIs(`AWS::EC2::${type}`, 0);
    }
    template.allResourcesProperties('AWS::EC2::SecurityGroup', { SecurityGroupIngress: Match.absent() });
    template.allResourcesProperties('AWS::RDS::DBInstance', { PubliclyAccessible: false });
    // Every VPC comes with a default security group that lets its members talk to each other. This empties it.
    template.resourceCountIs('Custom::VpcRestrictDefaultSG', 1);
  });
});

describe('documents bucket', () => {
  const template = Template.fromStack(configureApp(newApp()));

  test('is private, encrypted and versioned', () => {
    template.allResourcesProperties('AWS::S3::Bucket', {
      BucketEncryption: Match.anyValue(),
      PublicAccessBlockConfiguration: {
        BlockPublicAcls: true,
        BlockPublicPolicy: true,
        IgnorePublicAcls: true,
        RestrictPublicBuckets: true,
      },
    });
    template.hasResourceProperties('AWS::S3::Bucket', {
      VersioningConfiguration: { Status: 'Enabled' },
      LoggingConfiguration: Match.objectLike({ LogFilePrefix: 'documents/' }),
    });
  });

  test('refuses unencrypted connections', () => {
    template.allResourcesProperties('AWS::S3::BucketPolicy', {
      PolicyDocument: Match.objectLike({
        Statement: Match.arrayWith([
          Match.objectLike({ Effect: 'Deny', Condition: { Bool: { 'aws:SecureTransport': 'false' } } }),
        ]),
      }),
    });
  });
});

describe('deleting the stack', () => {
  const policies = (stage: string) => {
    const template = Template.fromStack(configureApp(newApp({ stage })));
    const of = (type: string) => Object.values(template.findResources(type)).map((r) => r.DeletionPolicy);
    const [cluster] = Object.values(template.findResources('AWS::RDS::DBCluster'));
    return {
      buckets: of('AWS::S3::Bucket'),
      cluster: of('AWS::RDS::DBCluster'),
      protected: cluster.Properties.DeletionProtection,
    };
  };

  test('dev leaves nothing behind to pay for', () => {
    expect(policies('dev')).toEqual({ buckets: ['Delete', 'Delete'], cluster: ['Delete'], protected: false });
  });

  test('prod keeps the files and a database snapshot', () => {
    expect(policies('prod')).toEqual({ buckets: ['Retain', 'Retain'], cluster: ['Snapshot'], protected: true });
  });
});

describe('stage context', () => {
  test('names the stack after another stage', () => {
    expect(configureApp(newApp({ stage: 'prod' })).stackName).toBe('docqa-prod');
  });

  test('rejects a stage name that would break resource names', () => {
    expect(() => configureApp(newApp({ stage: 'Prod_1' }))).toThrow(/stage must be/);
  });
});

describe('on an account with the Free plan', () => {
  const app = newApp({ region: 'ap-southeast-2', database: 'express' });
  const stack = configureApp(app);
  const template = Template.fromStack(stack);

  test('goes to Sydney, and only when asked', () => {
    expect(stack.region).toBe('ap-southeast-2');
    expect(() => configureApp(newApp({ region: 'us-east-1' }))).toThrow(/region must be one of/);
  });

  test('makes no cluster and no network, because that plan refuses them', () => {
    for (const type of ['AWS::RDS::DBCluster', 'AWS::RDS::DBInstance', 'AWS::EC2::VPC', 'AWS::EC2::SecurityGroup']) {
      template.resourceCountIs(type, 0);
    }
  });

  test('uses the cluster that scripts/express_db.py makes, under the same name', () => {
    const script = fs.readFileSync(path.join(REPO_ROOT, 'scripts', 'express_db.py'), 'utf8');
    expect(script).toContain('f"docqa-{stage}-express"');
    const [fn] = Object.values(template.findResources('AWS::Lambda::Function', {
      Properties: { Handler: 'app.handler.handler' },
    }));
    expect(JSON.stringify(fn.Properties.Environment.Variables.DB_CLUSTER_ARN)).toContain(':cluster:docqa-dev-express');
  });

  test('gives the app its own login instead of the admin, and still nothing by wildcard', () => {
    template.hasResourceProperties('AWS::SecretsManager::Secret', {
      GenerateSecretString: Match.objectLike({ SecretStringTemplate: '{"username":"docqa_app"}' }),
    });
    const [policy] = Object.values(template.findResources('AWS::IAM::Policy'));
    const statements: { Action: string | string[] }[] = policy.Properties.PolicyDocument.Statement;
    const services = new Set(statements.flatMap((s) => [s.Action].flat()).map((action) => action.split(':')[0]));
    expect([...services].sort()).toEqual(['bedrock', 'logs', 'rds-data', 'secretsmanager']);
    expect(JSON.stringify(statements)).not.toContain('*');
  });

  test('passes cdk-nag, and is refused for prod, whose data has to outlive a trial', () => {
    expect(() => app.synth()).not.toThrow();
    expect(() => configureApp(newApp({ database: 'express', stage: 'prod' }))).toThrow(/use the standard one/);
    expect(() => configureApp(newApp({ database: 'expres' }))).toThrow(/standard or express/);
  });
});

describe('the public demo', () => {
  const app = newApp({ region: 'ap-southeast-2', database: 'express', demo: 'public' });
  const template = Template.fromStack(configureApp(app));
  const only = (type: string) => {
    const found = Object.values(template.findResources(type));
    expect(found).toHaveLength(1);
    return found[0].Properties;
  };

  test('is only there when asked for, and a typing mistake publishes nothing', () => {
    const normal = Template.fromStack(configureApp(newApp({ region: 'ap-southeast-2', database: 'express' })));
    normal.resourceCountIs('AWS::CloudFront::Distribution', 0);
    normal.resourceCountIs('AWS::Lambda::Url', 0);
    expect(() => configureApp(newApp({ demo: 'true' }))).toThrow(/demo can only be public/);
  });

  test('opens only in India: the free Gemini API may not serve the EEA, the UK or Switzerland', () => {
    expect(COUNTRIES).toEqual(['IN']);
    expect(only('AWS::CloudFront::Distribution').DistributionConfig.Restrictions).toEqual({
      GeoRestriction: { RestrictionType: 'whitelist', Locations: ['IN'] },
    });
  });

  test('has no way around CloudFront', () => {
    expect(only('AWS::Lambda::Url').AuthType).toBe('AWS_IAM');
    expect(only('AWS::CloudFront::OriginAccessControl').OriginAccessControlConfig).toMatchObject({
      OriginAccessControlOriginType: 'lambda',
      SigningBehavior: 'always',
      SigningProtocol: 'sigv4',
    });
    const [distribution] = Object.keys(template.findResources('AWS::CloudFront::Distribution'));
    const permissions = Object.values(template.findResources('AWS::Lambda::Permission')).map((p) => p.Properties);
    const cloudfront = permissions.filter((p) => p.Principal === 'cloudfront.amazonaws.com');
    expect(cloudfront.map((p) => p.Action).sort()).toEqual(['lambda:InvokeFunction', 'lambda:InvokeFunctionUrl']);
    for (const permission of cloudfront) expect(JSON.stringify(permission.SourceArn)).toContain(distribution);
    expect(permissions.map((p) => p.Principal)).not.toContain('*');
    // The other door still takes only signed requests.
    const routes = Object.values(template.findResources('AWS::ApiGatewayV2::Route')).map((r) => r.Properties);
    expect(routes.find((r) => r.RouteKey === 'POST /ask')?.AuthorizationType).toBe('AWS_IAM');
  });

  test('shows the page and takes questions, and nothing else of the app', () => {
    const config = only('AWS::CloudFront::Distribution').DistributionConfig;
    expect(config.CacheBehaviors.map((b: { PathPattern: string }) => b.PathPattern)).toEqual(['/ask']);
    expect(config.DefaultCacheBehavior.AllowedMethods ?? ['GET', 'HEAD']).toEqual(['GET', 'HEAD']);

    const handler = new Function(`${only('AWS::CloudFront::Function').FunctionCode}; return handler;`)();
    expect(handler({ request: { uri: '/' } })).toEqual({ uri: '/' });
    for (const uri of ['/health/db', '/docs', '/ask/', '//', '/index.html']) {
      expect(handler({ request: { uri } })).toEqual({ statusCode: 404 });
    }
  });

  test('answers with Gemini, inside the limits, and cannot spend anything on Bedrock', () => {
    const [fn] = Object.values(
      template.findResources('AWS::Lambda::Function', { Properties: { Handler: 'app.handler.handler' } }),
    );
    expect(fn.Properties.Environment.Variables).toMatchObject({
      MODELS: 'gemini',
      PUBLIC_PAGE: 'true',
      QUESTIONS_A_DAY: '200',
      QUESTIONS_A_MINUTE: '5',
    });
    expect(Number(fn.Properties.Environment.Variables.ANSWER_SECONDS) + 5).toBeLessThan(fn.Properties.Timeout);
    const policies = JSON.stringify(template.findResources('AWS::IAM::Policy'));
    expect(policies).not.toContain('bedrock');
    expect(policies).not.toContain('"*"');
  });

  test('leaves Google\'s daily limit enough room for the pipeline', () => {
    const budget = fs.readFileSync(path.join(REPO_ROOT, 'scripts', 'gemini_budget.py'), 'utf8');
    const [, pipeline] = budget.match(/^DAILY = (\d+)/m)!;
    expect(200 + Number(pipeline)).toBeLessThan(500);
  });

  test('passes cdk-nag', () => {
    expect(() => app.synth()).not.toThrow();
  });
});
