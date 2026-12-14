# Tenant pool pre-token-generation trigger (Lambda, linux/amd64). Built by Pulumi
# (infra/assay_infra/auth.py) with the repository root as the build context.
# It needs only boto3, which the digest-pinned Lambda base image provides, so nothing is
# installed: the image is the base plus two source files.

FROM public.ecr.aws/lambda/python:3.14@sha256:e96ab9df3d4b686a3d39301c4e558f83cf0c48d9a2d92144394a3126077290a8
# Lambda runs code as a non-root user. The directory is created first: COPY --chmod would
# otherwise give the directory it creates the files' mode, leaving it untraversable.
RUN install -d -m 0755 ${LAMBDA_TASK_ROOT}/assay_api
COPY --chmod=0444 api/assay_api/__init__.py api/assay_api/claims.py api/assay_api/cognito_pre_token.py ${LAMBDA_TASK_ROOT}/assay_api/
CMD ["assay_api.cognito_pre_token.handler"]
