import * as cdk from 'aws-cdk-lib/core';
import { Match, Template } from 'aws-cdk-lib/assertions';
import { configureApp } from '../lib/docqa-app';

// Skip bundling (no pip download in unit tests); the asset hash comes from the source files anyway.
function newApp(context: Record<string, unknown> = {}): cdk.App {
  return new cdk.App({ context: { 'aws:cdk:bundling-stacks': [], ...context } });
}

describe('docqa stack', () => {
  const app = newApp();
  const stack = configureApp(app);
  const template = Template.fromStack(stack);

  test('is named after the stage', () => {
    expect(stack.stackName).toBe('docqa-dev');
  });

  test('runs the FastAPI app on an arm64 Python 3.13 Lambda', () => {
    template.hasResourceProperties('AWS::Lambda::Function', {
      Runtime: 'python3.13',
      Architectures: ['arm64'],
      Handler: 'app.handler.handler',
      Timeout: 25,
      Environment: { Variables: { STAGE: 'dev' } },
    });
  });

  test('exposes GET /health through an HTTP API', () => {
    template.hasResourceProperties('AWS::ApiGatewayV2::Route', { RouteKey: 'GET /health' });
    template.resourceCountIs('AWS::ApiGatewayV2::Route', 1);
  });

  test('throttles the default stage and writes access logs', () => {
    template.hasResourceProperties('AWS::ApiGatewayV2::Stage', {
      StageName: '$default',
      AutoDeploy: true,
      DefaultRouteSettings: { ThrottlingRateLimit: 10, ThrottlingBurstLimit: 20 },
      AccessLogSettings: Match.objectLike({ DestinationArn: Match.anyValue() }),
    });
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
});

describe('stage context', () => {
  test('names the stack after another stage', () => {
    expect(configureApp(newApp({ stage: 'prod' })).stackName).toBe('docqa-prod');
  });

  test('rejects a stage name that would break resource names', () => {
    expect(() => configureApp(newApp({ stage: 'Prod_1' }))).toThrow(/stage must be/);
  });
});
