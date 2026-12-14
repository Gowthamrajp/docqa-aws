#!/usr/bin/env node
import * as cdk from 'aws-cdk-lib/core';
import { configureApp } from '../lib/docqa-app';

configureApp(new cdk.App());
