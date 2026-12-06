# Image used by `anvil test`. Build once, deliberately, with network access:
#   docker build -f docker/test-runner.Dockerfile -t anvil-test-runner:py312 docker/
# The build context is docker/ only, so repository code and setup hooks are never copied in or
# executed. Anvil itself is NOT installed here; `anvil test` mounts a read-only snapshot and sets
# PYTHONPATH, so no build backend or repository hook runs during test execution.
# The tag is mutable; for stricter reproducibility pin the base image by digest after verifying it.
FROM python:3.12-slim

ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
COPY requirements-test.txt /tmp/requirements-test.txt
RUN python -m pip install -r /tmp/requirements-test.txt && rm /tmp/requirements-test.txt

USER 65534:65534
