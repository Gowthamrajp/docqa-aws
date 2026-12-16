import * as cdk from 'aws-cdk-lib/core';
import * as iam from 'aws-cdk-lib/aws-iam';
import * as rds from 'aws-cdk-lib/aws-rds';
import * as secretsmanager from 'aws-cdk-lib/aws-secretsmanager';
import { Construct } from 'constructs';
import { AppDatabase } from './database';

/**
 * The database on an AWS account with the Free plan, which refuses the cluster in database.ts (DECISIONS.md, entry 32).
 *
 * scripts/express_db.py makes the cluster, because CloudFormation has no setting for that kind. This only knows its name,
 * makes the password of the app's own login, and hands out access. There is no VPC. The cluster has a public address
 * instead, and that takes only IAM tokens over TLS; the app doesn't use it, it goes through the Data API.
 */
export class ExpressDatabase extends Construct implements AppDatabase {
  readonly clusterArn: string;
  readonly secretArn: string;
  private readonly cluster: rds.IDatabaseCluster;

  constructor(scope: Construct, id: string, { stage }: { readonly stage: string }) {
    super(scope, id);

    const login = new secretsmanager.Secret(this, 'Login', {
      description: `docqa ${stage}: the API's login to its own database, which is not the admin`,
      generateSecretString: {
        secretStringTemplate: JSON.stringify({ username: 'docqa_app' }),
        generateStringKey: 'password',
        excludePunctuation: true,
        passwordLength: 40,
      },
      removalPolicy: cdk.RemovalPolicy.DESTROY,
    });
    cdk.Validations.of(login).acknowledge({
      id: 'AwsSolutions-SMG4',
      reason: 'Only a trial on the Free plan uses this, and that account closes after six months. database.ts rotates.',
    });

    this.cluster = rds.DatabaseCluster.fromDatabaseClusterAttributes(this, 'Cluster', {
      clusterIdentifier: `docqa-${stage}-express`, // the name in scripts/express_db.py
      secret: login,
      dataApiEnabled: true,
    });
    this.clusterArn = this.cluster.clusterArn;
    this.secretArn = login.secretArn;
  }

  grantDataApiAccess(role: iam.Role): void {
    this.cluster.grantDataApiAccess(role);
  }
}
