# AWS's official Lambda base image -- this is what makes it runnable AS a
# Lambda function, not just a regular Docker container. It already knows
# how to find and call the "handler" function Lambda expects.
FROM public.ecr.aws/lambda/python:3.11

# Lambda's base image expects code in /var/task
COPY requirements.txt .
RUN pip install -r requirements.txt --target "${LAMBDA_TASK_ROOT}"

COPY src/ingest.py ${LAMBDA_TASK_ROOT}
COPY src/lambda_handler.py ${LAMBDA_TASK_ROOT}
COPY src/range_handler.py ${LAMBDA_TASK_ROOT}
COPY src/plan_handler.py ${LAMBDA_TASK_ROOT}
COPY src/spatial.py ${LAMBDA_TASK_ROOT}
COPY src/regions.py ${LAMBDA_TASK_ROOT}

# One image, several Lambda functions. This default runs the original daily
# function (lambda_handler.handler). The month-processing function overrides this
# command with range_handler.handler, and the refresh planner with plan_handler.handler.
CMD ["lambda_handler.handler"]
