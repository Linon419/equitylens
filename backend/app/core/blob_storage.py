from functools import lru_cache
from typing import Any


def create_s3_client(
    endpoint_url: str,
    access_key_id: str,
    secret_access_key: str,
    region_name: str = "us-east-1",
) -> Any:
    import boto3

    return boto3.client(
        "s3",
        endpoint_url=endpoint_url,
        aws_access_key_id=access_key_id,
        aws_secret_access_key=secret_access_key,
        region_name=region_name,
    )


def create_vercel_blob_client(token: str) -> Any:
    from vercel.blob import AsyncBlobClient

    return AsyncBlobClient(token=token)


@lru_cache(maxsize=8)
def get_cached_s3_client(
    endpoint_url: str,
    access_key_id: str,
    secret_access_key: str,
    region_name: str = "us-east-1",
) -> Any:
    return create_s3_client(
        endpoint_url=endpoint_url,
        access_key_id=access_key_id,
        secret_access_key=secret_access_key,
        region_name=region_name,
    )


@lru_cache(maxsize=8)
def get_cached_vercel_blob_client(token: str) -> Any:
    return create_vercel_blob_client(token)
