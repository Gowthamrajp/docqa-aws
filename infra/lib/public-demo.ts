import * as cdk from 'aws-cdk-lib/core';
import * as lambda from 'aws-cdk-lib/aws-lambda';
import * as secretsmanager from 'aws-cdk-lib/aws-secretsmanager';
import { Construct } from 'constructs';

/** app/settings.py reads these. The limits are explained in DECISIONS.md, entry 35. */
export const DEMO_ENVIRONMENT = {
  MODELS: 'gemini',
  PUBLIC_PAGE: 'true', // also lets in only visitors from India (app/country.py)
  QUESTIONS_A_DAY: '200', // of Google's 500. The pipeline may use 120 (scripts/gemini_budget.py).
  QUESTIONS_A_MINUTE: '5', // of Google's 15. The pipeline asks up to 10.
  ANSWER_SECONDS: '22', // a last attempt can run 5 seconds over, and the Lambda is stopped at 29
};

/** The same page on GitHub Pages, at a short address (scripts/build_site.py). Browsers let no other site ask from its own pages. */
export const DEMO_SITE = 'https://gowthamrajp.github.io';

/** Requests a second for the whole demo, page views included. API Gateway turns the rest away before they cost anything. */
export const DEMO_THROTTLE = { rateLimit: 5, burstLimit: 10 };

export interface PublicDemoProps {
  readonly stage: string;
  readonly fn: lambda.Function;
  readonly url: string;
}

/**
 * What a page with answers from Google's free Gemini API needs besides the open routes in docqa-stack.ts: a place for the
 * key, and the outputs that the scripts read. Why the HTTP API and not CloudFront: DECISIONS.md, entry 36.
 */
export class PublicDemo extends Construct {
  constructor(scope: Construct, id: string, { stage, fn, url }: PublicDemoProps) {
    super(scope, id);

    const key = new secretsmanager.Secret(this, 'GeminiKey', {
      description: `docqa ${stage}: the free Gemini key. "python -m scripts.gemini_key aws" puts it here.`,
      removalPolicy: cdk.RemovalPolicy.DESTROY,
    });
    cdk.Validations.of(key).acknowledge({
      id: 'AwsSolutions-SMG4',
      reason: 'Google has no way to renew this key by program. The owner makes a new one and runs the script again.',
    });
    key.grantRead(fn);
    fn.addEnvironment('GEMINI_SECRET_ARN', key.secretArn); // where the key is, not the key itself

    new cdk.CfnOutput(cdk.Stack.of(this), 'DemoUrl', { value: url });
    // scripts/gemini_key.py reads the first by name, and scripts/aws_env.py the second.
    new cdk.CfnOutput(cdk.Stack.of(this), 'GeminiSecretArn', { value: key.secretArn });
    new cdk.CfnOutput(cdk.Stack.of(this), 'Models', { value: DEMO_ENVIRONMENT.MODELS });
  }
}
