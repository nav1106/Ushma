# Python 3.12 Lambda base image (the version this was tested on; Mangum's
# event-loop handling should be re-tested before moving to a newer Python).
FROM public.ecr.aws/lambda/python:3.12

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt --target "${LAMBDA_TASK_ROOT}"

# app.py and storage.py. boto3 is already included in Lambda's base image.
COPY src/ ${LAMBDA_TASK_ROOT}/

# Lambda calls the `handler` object defined in app.py (the Mangum adapter)
CMD ["app.handler"]
