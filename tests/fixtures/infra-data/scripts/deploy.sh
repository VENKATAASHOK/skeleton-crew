#!/bin/bash
cd infra && pulumi up --yes --stack prod
flyway migrate
