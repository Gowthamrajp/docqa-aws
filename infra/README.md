# infra: the CDK app

`bin/docqa.ts` builds the app through `lib/docqa-app.ts`, which sets the stage (`-c stage=…`, default `dev`), tags
every resource and adds cdk-nag's AwsSolutions checks. `lib/docqa-stack.ts` holds the resources. `lib/python-asset.ts`
packages the FastAPI app by running `../scripts/build_lambda.py` (no Docker).

* `npm run build`   type-check
* `npm test`        Jest tests, including cdk-nag (synth fails on any finding that isn't fixed or acknowledged)
* `npx cdk synth`   CloudFormation template; also bundles the Lambda
* `npx cdk diff`    compare with the deployed stack
* `npx cdk deploy`  deploy to the account and region of your AWS CLI profile

Set `PYTHON` if your Python 3.13 isn't called `python` (Windows) or `python3` (macOS, Linux).
