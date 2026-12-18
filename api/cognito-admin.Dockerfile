# Cognito admin Lambda (linux/amd64): invites tenant-pool users from outside the VPC. Built
# by Pulumi (infra/assay_infra/provisioning.py) with the repository root as the build
# context. It needs only boto3, which the digest-pinned Lambda base image provides, so
# nothing is installed: the image is the base plus three source files.

FROM public.ecr.aws/lambda/python:3.14@sha256:ac9733382b5be786342d4b61733b9ffac44c1d8868158137052ac542b20437f7
# Lambda runs code as a non-root user. The directory is created first: COPY --chmod would
# otherwise give the directory it creates the files' mode, leaving it untraversable.
RUN install -d -m 0755 ${LAMBDA_TASK_ROOT}/assay_api
COPY --chmod=0444 api/assay_api/__init__.py api/assay_api/claims.py api/assay_api/cognito_admin.py ${LAMBDA_TASK_ROOT}/assay_api/
CMD ["assay_api.cognito_admin.handler"]
