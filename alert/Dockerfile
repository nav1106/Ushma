# boto3 is already part of Lambda's Python image, and the alert code uses nothing else.
FROM public.ecr.aws/lambda/python:3.12

COPY src/alert_rules.py ${LAMBDA_TASK_ROOT}
COPY src/alert_handler.py ${LAMBDA_TASK_ROOT}

CMD ["alert_handler.handler"]
