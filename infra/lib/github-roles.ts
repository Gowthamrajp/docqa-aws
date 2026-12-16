import * as cdk from 'aws-cdk-lib/core';
import * as iam from 'aws-cdk-lib/aws-iam';
import { Construct } from 'constructs';
import { CHAT_MODEL_ID, grantModels, JUDGE_MODEL_ID } from './bedrock';

export interface GithubRolesProps extends cdk.StackProps {
  /**
   * The only repository that may use these roles, as GitHub writes it in its tokens. A repository created after
   * 15 July 2026 has ID numbers in it: owner@123/name@456. An older one is just owner/name.
   */
  readonly repository: string;
  readonly stage: string;
}

const ISSUER = 'token.actions.githubusercontent.com';
const REPOSITORY = /^([\w.-]+\/[\w.-]+|[\w.-]+@\d+\/[\w.-]+@\d+)$/;

/**
 * How GitHub Actions gets into AWS without a stored key. GitHub signs a short-lived token that names the repository and
 * the environment of the job, and AWS swaps it for credentials that last an hour.
 *
 * check    environment "<stage>-check", no approval: may run the evaluation on Bedrock and read the stack's template
 * deploy   environment "<stage>", which waits for a person in GitHub: may start a CDK deployment
 *
 * Deployed once by hand. The steps are at the top of .github/workflows/deploy.yml.
 */
export class GithubRolesStack extends cdk.Stack {
  constructor(scope: Construct, id: string, props: GithubRolesProps) {
    super(scope, id, props);
    const { repository, stage } = props;
    if (!REPOSITORY.test(repository)) {
      throw new Error(`github must be owner/name or owner@id/name@id, got "${repository}"`);
    }
    const provider = new iam.OidcProviderNative(this, 'GitHub', {
      url: `https://${ISSUER}`,
      clientIds: ['sts.amazonaws.com'],
    });

    const role = (name: string, environment: string) => {
      const made = new iam.Role(this, name, {
        description: `GitHub Actions in ${repository.replace(/@\d+/g, '')}, environment ${environment}`,
        maxSessionDuration: cdk.Duration.hours(1),
        assumedBy: new iam.WebIdentityPrincipal(provider.oidcProviderArn, {
          // Equals, not Like: a pattern here is how other people's repositories get in.
          StringEquals: {
            [`${ISSUER}:aud`]: 'sts.amazonaws.com',
            [`${ISSUER}:sub`]: `repo:${repository}:environment:${environment}`,
          },
        }),
      });
      new cdk.CfnOutput(this, `${name}Arn`, { value: made.roleArn });
      return made;
    };

    // Not CDK's own lookup role, although "cdk diff" would like it: that one can read the whole account, uploaded
    // documents included, and nobody approves this job.
    const check = role('CheckRole', `${stage}-check`);
    grantModels(check, [CHAT_MODEL_ID, JUDGE_MODEL_ID]);
    check.addToPolicy(
      new iam.PolicyStatement({
        sid: 'ReadTheStack',
        actions: ['cloudformation:DescribeStacks', 'cloudformation:GetTemplate'],
        resources: [this.arn('cloudformation', `stack/docqa-${stage}/*`)],
      }),
    );
    check.addToPolicy(
      new iam.PolicyStatement({
        sid: 'Guardrail',
        actions: ['bedrock:ApplyGuardrail'],
        resources: [this.arn('bedrock', 'guardrail/*')],
      }),
    );
    cdk.Validations.of(check).acknowledge({
      id: 'AwsSolutions-IAM5',
      reason:
        'AWS gives the stack and the guardrail a random ID when it makes them. Both statements only read or run a check.',
    });

    // The roles that "cdk bootstrap" made. They hold the real permissions; this role can only borrow them.
    const borrowed = ['lookup', 'file-publishing', 'deploy'].map((name) => `cdk-hnb659fds-${name}-role`);
    role('DeployRole', stage).addToPolicy(
      new iam.PolicyStatement({
        sid: 'CdkRoles',
        actions: ['sts:AssumeRole'],
        resources: borrowed.map(
          (name) => `arn:${this.partition}:iam::${this.account}:role/${name}-${this.account}-${this.region}`,
        ),
      }),
    );
  }

  private arn(service: string, resource: string): string {
    return `arn:${this.partition}:${service}:${this.region}:${this.account}:${resource}`;
  }
}
