import * as cdk from 'aws-cdk-lib/core';
import * as cloudfront from 'aws-cdk-lib/aws-cloudfront';
import * as origins from 'aws-cdk-lib/aws-cloudfront-origins';
import * as lambda from 'aws-cdk-lib/aws-lambda';
import * as secretsmanager from 'aws-cdk-lib/aws-secretsmanager';
import { Construct } from 'constructs';

/**
 * Google's terms keep its free API away from users in the EEA, the UK and Switzerland, so only countries on this list can
 * open the page. https://aistudio.google.com/docs/terms
 */
export const COUNTRIES = ['IN'];

/** app/settings.py reads these. The limits are explained in DECISIONS.md, entry 35. */
export const DEMO_ENVIRONMENT = {
  MODELS: 'gemini',
  PUBLIC_PAGE: 'true',
  QUESTIONS_A_DAY: '200', // of Google's 500. The pipeline may use 120 (scripts/gemini_budget.py).
  QUESTIONS_A_MINUTE: '5', // of Google's 15. The pipeline asks up to 10.
  ANSWER_SECONDS: '22', // a last attempt can run 5 seconds over, and the Lambda is stopped at 29
};

export interface PublicDemoProps {
  readonly stage: string;
  readonly fn: lambda.Function;
}

/**
 * A page that anyone in India can open, with answers from Google's free Gemini API (DECISIONS.md, entry 35).
 *
 * CloudFront is the only way in. The function gets an address of its own, but that address takes only requests that AWS has
 * signed, and only this distribution may have them signed. So nobody can go around the country list.
 */
export class PublicDemo extends Construct {
  constructor(scope: Construct, id: string, { stage, fn }: PublicDemoProps) {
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

    const address = fn.addFunctionUrl({ authType: lambda.FunctionUrlAuthType.AWS_IAM });
    const origin = origins.FunctionUrlOrigin.withOriginAccessControl(address, {
      readTimeout: cdk.Duration.seconds(30), // just over the function's own 29
    });

    // The app has more paths, such as /health/db, which wakes the database. None of them is for the public.
    const onlyThePage = new cloudfront.Function(this, 'OnlyThePage', {
      comment: `docqa ${stage}: 404 for everything but the page`,
      runtime: cloudfront.FunctionRuntime.JS_2_0,
      code: cloudfront.FunctionCode.fromInline(
        "function handler(event) { return event.request.uri === '/' ? event.request : { statusCode: 404 }; }",
      ),
    });

    const distribution = new cloudfront.Distribution(this, 'Distribution', {
      comment: `docqa ${stage}: the public demo`,
      geoRestriction: cloudfront.GeoRestriction.allowlist(...COUNTRIES),
      priceClass: cloudfront.PriceClass.PRICE_CLASS_200, // the cheapest class that has edge locations in India
      defaultBehavior: {
        origin,
        cachePolicy: cloudfront.CachePolicy.CACHING_OPTIMIZED, // the app says 5 minutes, so few views reach the Lambda
        viewerProtocolPolicy: cloudfront.ViewerProtocolPolicy.REDIRECT_TO_HTTPS,
        responseHeadersPolicy: cloudfront.ResponseHeadersPolicy.SECURITY_HEADERS,
        functionAssociations: [{ function: onlyThePage, eventType: cloudfront.FunctionEventType.VIEWER_REQUEST }],
      },
      additionalBehaviors: {
        '/ask': {
          origin,
          allowedMethods: cloudfront.AllowedMethods.ALLOW_ALL, // the only set that has POST
          cachePolicy: cloudfront.CachePolicy.CACHING_DISABLED,
          originRequestPolicy: cloudfront.OriginRequestPolicy.ALL_VIEWER_EXCEPT_HOST_HEADER,
          viewerProtocolPolicy: cloudfront.ViewerProtocolPolicy.HTTPS_ONLY,
          responseHeadersPolicy: cloudfront.ResponseHeadersPolicy.SECURITY_HEADERS,
        },
      },
    });
    cdk.Validations.of(distribution).acknowledge(
      {
        id: 'AwsSolutions-CFR2',
        reason: 'A web firewall costs about $6 a month. The app has its own limits for a day and a minute.',
      },
      {
        id: 'AwsSolutions-CFR3',
        reason: 'Access logs would keep the addresses of visitors, and nobody needs them for a demo.',
      },
      {
        id: 'AwsSolutions-CFR4',
        reason: 'CloudFront sets the TLS version itself on its own *.cloudfront.net name. The demo has no domain.',
      },
    );

    new cdk.CfnOutput(cdk.Stack.of(this), 'DemoUrl', { value: `https://${distribution.distributionDomainName}` });
    // scripts/gemini_key.py reads the first by name, and scripts/aws_env.py the second.
    new cdk.CfnOutput(cdk.Stack.of(this), 'GeminiSecretArn', { value: key.secretArn });
    new cdk.CfnOutput(cdk.Stack.of(this), 'Models', { value: DEMO_ENVIRONMENT.MODELS });
  }
}
