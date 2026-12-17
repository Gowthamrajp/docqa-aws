import * as cdk from 'aws-cdk-lib/core';
import { AwsSolutionsChecks } from 'cdk-nag';
import { DocqaStack } from './docqa-stack';
import { GithubRolesStack } from './github-roles';

/**
 * Mumbai: entry 6 in DECISIONS.md. Set here, so a terminal with another default region can't deploy a second copy.
 * "-c region=ap-southeast-2" picks Sydney, for an account that AWS keeps in that region (entry 32).
 */
export const REGION = 'ap-south-1';
const REGIONS = [REGION, 'ap-southeast-2'];

/** Builds the stacks, tags and checks on an App. bin/docqa.ts and the tests share it, so tests see what deploys. */
export function configureApp(app: cdk.App): DocqaStack {
  const stage: string = app.node.tryGetContext('stage') ?? 'dev';
  if (!/^[a-z][a-z0-9-]{1,15}$/.test(stage)) {
    throw new Error(`stage must be lowercase letters, digits and dashes, got "${stage}"`);
  }
  const region: string = app.node.tryGetContext('region') ?? REGION;
  if (!REGIONS.includes(region)) {
    throw new Error(`region must be one of ${REGIONS.join(', ')}, got "${region}"`);
  }
  const database: string = app.node.tryGetContext('database') ?? 'standard';
  if (database !== 'standard' && database !== 'express') {
    throw new Error(`database must be standard or express, got "${database}"`);
  }
  if (database === 'express' && stage === 'prod') {
    throw new Error('prod keeps its data, and an express database is for trying things out: use the standard one');
  }
  // A page for everyone in India (entry 35). Any other value is an error, so a typing mistake can't publish anything.
  const demo: string | undefined = app.node.tryGetContext('demo');
  if (demo !== undefined && demo !== 'public') {
    throw new Error(`demo can only be public, got "${demo}"`);
  }

  const stack = new DocqaStack(app, `docqa-${stage}`, {
    stage,
    database,
    publicDemo: demo === 'public',
    description: `Document Q&A over any PDF set, with citations (${stage})`,
    // The account comes from your AWS CLI profile, and stays undefined when there are no credentials, as in CI.
    env: { account: process.env.CDK_DEFAULT_ACCOUNT, region },
  });

  // The pipeline's way into AWS. Only made when asked for, so a normal deploy never touches who may deploy.
  const repository: string | undefined = app.node.tryGetContext('github');
  if (repository) {
    new GithubRolesStack(app, 'docqa-github', {
      repository,
      stage,
      description: 'Lets GitHub Actions evaluate and deploy docqa without a stored key',
      env: { account: process.env.CDK_DEFAULT_ACCOUNT, region },
    });
  }

  // Every resource reports its cost under these tags once 'project' is turned on as a cost allocation tag.
  cdk.Tags.of(app).add('project', 'docqa');
  cdk.Tags.of(app).add('stage', stage);

  // Synth stops on any AwsSolutions finding that isn't fixed or acknowledged with a reason.
  cdk.Validations.of(app).addPlugins(new AwsSolutionsChecks(app, { verbose: true }));
  return stack;
}
