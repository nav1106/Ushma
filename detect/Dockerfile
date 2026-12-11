# Python 3.12 Lambda base image; pandas and numpy are pinned to the versions
# the tests ran against. boto3 is already included in Lambda's base image.
FROM public.ecr.aws/lambda/python:3.12

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt --target "${LAMBDA_TASK_ROOT}"

COPY src/ ${LAMBDA_TASK_ROOT}/

CMD ["merge_handler.handler"]
