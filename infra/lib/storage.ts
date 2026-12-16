import * as cdk from 'aws-cdk-lib/core';
import * as s3 from 'aws-cdk-lib/aws-s3';
import { Construct } from 'constructs';

export interface DocumentStoreProps {
  /** True keeps the files when the stack is deleted. False deletes them with it. */
  readonly keepData: boolean;
}

/** The bucket PDFs are uploaded to, under uploads/<workspace>/, and the bucket that records who touched them. */
export class DocumentStore extends Construct {
  readonly bucket: s3.Bucket;

  constructor(scope: Construct, id: string, { keepData }: DocumentStoreProps) {
    super(scope, id);
    const common: s3.BucketProps = {
      encryption: s3.BucketEncryption.S3_MANAGED,
      blockPublicAccess: s3.BlockPublicAccess.BLOCK_ALL,
      enforceSSL: true,
      minimumTLSVersion: 1.2,
      removalPolicy: keepData ? cdk.RemovalPolicy.RETAIN : cdk.RemovalPolicy.DESTROY,
      autoDeleteObjects: !keepData, // CloudFormation can't delete a bucket that still has files in it
    };

    const accessLogs = new s3.Bucket(this, 'AccessLogs', {
      ...common,
      lifecycleRules: [{ expiration: cdk.Duration.days(90) }],
    });

    this.bucket = new s3.Bucket(this, 'Documents', {
      ...common,
      versioned: true, // an overwrite or a delete can be undone for 30 days
      serverAccessLogsBucket: accessLogs,
      serverAccessLogsPrefix: 'documents/',
      lifecycleRules: [
        {
          noncurrentVersionExpiration: cdk.Duration.days(30),
          abortIncompleteMultipartUploadAfter: cdk.Duration.days(7),
        },
      ],
    });
  }
}
