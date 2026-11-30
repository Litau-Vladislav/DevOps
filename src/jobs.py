"""Job producer and result verifier used by make run and make ci."""

import json
import os
import sys
import time

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

QUEUE_URL = os.environ["QUEUE_URL"]
BUCKET_NAME = os.environ["BUCKET_NAME"]
RESULT_KEY = os.environ.get("RESULT_KEY", "result.json")
RESULT_WAIT_SECONDS = int(os.environ.get("RESULT_WAIT_SECONDS", "180"))
REQUIRED_FIELDS = {"text", "author", "tags"}


def aws_client(service: str):
    return boto3.client(
        service,
        endpoint_url=os.environ.get("AWS_ENDPOINT_URL") or None,
        region_name=os.environ.get("AWS_DEFAULT_REGION", "us-east-1"),
        aws_access_key_id=os.environ.get("AWS_ACCESS_KEY_ID", "test"),
        aws_secret_access_key=os.environ.get("AWS_SECRET_ACCESS_KEY", "test"),
        config=Config(s3={"addressing_style": "path"}),
    )


def drop_previous_result(s3) -> None:
    """Remove an old object so verification cannot pass on a stale result."""
    s3.delete_object(Bucket=BUCKET_NAME, Key=RESULT_KEY)
    print(f"Removed previous s3://{BUCKET_NAME}/{RESULT_KEY}", flush=True)


def send() -> None:
    s3 = aws_client("s3")
    sqs = aws_client("sqs")
    drop_previous_result(s3)
    body = json.dumps({"key": RESULT_KEY})
    response = sqs.send_message(QueueUrl=QUEUE_URL, MessageBody=body)
    print(f"Sent one job: {response['MessageId']} body={body}", flush=True)


def read_result(s3) -> None:
    deadline = time.monotonic() + RESULT_WAIT_SECONDS
    while time.monotonic() < deadline:
        try:
            obj = s3.get_object(Bucket=BUCKET_NAME, Key=RESULT_KEY)
        except ClientError as exc:
            if exc.response["Error"]["Code"] in {"NoSuchKey", "404"}:
                time.sleep(2)
                continue
            raise

        raw = obj["Body"].read().decode("utf-8")
        if not raw.strip():
            raise SystemExit("Result object is empty")
        data = json.loads(raw)
        if not isinstance(data, list) or not data:
            raise SystemExit("Result JSON must be a non-empty list")
        if not all(isinstance(q, dict) and REQUIRED_FIELDS <= q.keys() for q in data):
            raise SystemExit("Invalid quote structure in result JSON")

        print(
            f"Validated {len(data)} quotes from s3://{BUCKET_NAME}/{RESULT_KEY}",
            flush=True,
        )
        return

    raise SystemExit(f"Result did not appear within {RESULT_WAIT_SECONDS}s")


def assert_queue_empty(sqs) -> None:
    names = [
        "ApproximateNumberOfMessages",
        "ApproximateNumberOfMessagesNotVisible",
    ]
    deadline = time.monotonic() + 30
    while True:
        attrs = sqs.get_queue_attributes(
            QueueUrl=QUEUE_URL, AttributeNames=names
        )["Attributes"]
        visible = int(attrs["ApproximateNumberOfMessages"])
        in_flight = int(attrs["ApproximateNumberOfMessagesNotVisible"])

        if visible == 0 and in_flight == 0:
            print("Queue is empty: processed message was deleted", flush=True)
            return
        if time.monotonic() >= deadline:
            raise SystemExit(
                f"Queue is not empty: visible={visible}, in_flight={in_flight}"
            )
        time.sleep(2)


def verify() -> None:
    read_result(aws_client("s3"))
    assert_queue_empty(aws_client("sqs"))


def main() -> None:
    command = sys.argv[1] if len(sys.argv) > 1 else ""
    if command == "send":
        send()
    elif command == "verify":
        verify()
    else:
        raise SystemExit("usage: jobs.py send|verify")


if __name__ == "__main__":
    main()
