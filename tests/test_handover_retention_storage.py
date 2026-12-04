"""Real boto3 serialization with stubbed transport; optional local HTTP S3 simulation."""
import os
from types import SimpleNamespace

import boto3
from botocore.config import Config
from botocore.stub import Stubber
from botocore.exceptions import ClientError
import pytest

from app.handover_retention import Storage

BUCKET = 'nadree-synthetic-test'
PREFIXES = ('handover-media/root/synthetic/', 'handover-upload-tmp/synthetic/')
ENDPOINT = os.getenv('NADREE_TEST_S3_ENDPOINT')


def adapter(endpoint=None):
    settings = SimpleNamespace(s3_image_bucket=BUCKET, s3_image_region='ap-northeast-2', s3_image_url_ttl_seconds=900)
    s3 = boto3.client('s3', region_name=settings.s3_image_region, endpoint_url=endpoint,
        aws_access_key_id='synthetic', aws_secret_access_key='synthetic-test-only',
        config=Config(signature_version='s3v4', retries={'max_attempts': 0}, s3={'addressing_style': 'path'}))
    return Storage(settings, s3=s3)


def test_purge_deletes_all_versions_before_markers():
    storage = adapter()
    with Stubber(storage.adapter.client()) as s3:
        for bucket in [BUCKET]:
            for prefix in PREFIXES:
                key = prefix + 'file.jpg'
                s3.add_response('list_object_versions', {'IsTruncated': False,
                    'Versions': [{'Key': key, 'VersionId': 'v1'}, {'Key': key, 'VersionId': 'null'}],
                    'DeleteMarkers': [{'Key': key, 'VersionId': 'deleted'}]}, {'Bucket': bucket, 'Prefix': prefix})
                s3.add_response('delete_objects', {}, {'Bucket': bucket, 'Delete': {'Objects': [{'Key': key, 'VersionId': 'v1'}, {'Key': key, 'VersionId': 'null'}], 'Quiet': True}})
                s3.add_response('delete_objects', {}, {'Bucket': bucket, 'Delete': {'Objects': [{'Key': key, 'VersionId': 'deleted'}], 'Quiet': True}})
        storage.purge(PREFIXES)
        s3.assert_no_pending_responses()
    storage.close()


def test_partial_s3_errors_leave_delete_markers_in_place():
    storage = adapter()
    key = PREFIXES[0] + 'file'
    with Stubber(storage.adapter.client()) as s3:
        s3.add_response('list_object_versions', {'IsTruncated': False, 'Versions': [{'Key': key, 'VersionId': 'v1'}], 'DeleteMarkers': [{'Key': key, 'VersionId': 'marker'}]}, {'Bucket': BUCKET, 'Prefix': PREFIXES[0]})
        s3.add_response('delete_objects', {'Errors': [{'Key': key, 'VersionId': 'v1', 'Code': 'AccessDenied'}]}, {'Bucket': BUCKET, 'Delete': {'Objects': [{'Key': key, 'VersionId': 'v1'}], 'Quiet': True}})
        with pytest.raises(RuntimeError):
            storage.purge(PREFIXES)
        s3.assert_no_pending_responses()
    storage.close()


def test_delete_batches_are_limited_to_one_thousand_objects():
    storage = adapter()
    keys = [{'Key': PREFIXES[0] + str(i)} for i in range(1001)]
    with Stubber(storage.adapter.client()) as s3:
        for group in [keys[:1000], keys[1000:]]:
            s3.add_response('delete_objects', {}, {'Bucket': BUCKET, 'Delete': {'Objects': group, 'Quiet': True}})
        storage.delete(keys)
        s3.assert_no_pending_responses()
    storage.close()


def test_real_sdk_presigned_url_uses_the_bounded_lifetime():
    from urllib.parse import parse_qs, urlsplit
    storage = adapter()
    value = storage.adapter.url(PREFIXES[0] + 'file.jpg', ttl=30)
    assert parse_qs(urlsplit(value).query)['X-Amz-Expires'] == ['30']
    storage.close()


def test_unexpected_prefix_is_not_deleted():
    storage = adapter()
    with Stubber(storage.adapter.client()) as s3:
        s3.add_response('list_object_versions', {'IsTruncated': False, 'Versions': [{'Key': 'models/keep.jpg', 'VersionId': 'null'}]}, {'Bucket': BUCKET, 'Prefix': PREFIXES[0]})
        with pytest.raises(ValueError):
            storage.purge(PREFIXES)
        s3.assert_no_pending_responses()
    storage.close()


@pytest.mark.skipif(not ENDPOINT, reason='Local S3 simulation not running')
@pytest.mark.parametrize('case', ['retention', 'retention-partial', 'unavailable'])
def test_real_sdk_list_and_delete_against_local_simulation(case):
    assert ENDPOINT.startswith(('http://127.0.0.1:', 'http://localhost:'))
    storage = adapter(ENDPOINT)
    paths = ('handover-media/root/' + case + '/',)
    if case == 'retention':
        storage.purge(paths)
        remaining = storage.adapter.client().list_object_versions(Bucket=BUCKET, Prefix=paths[0])
        assert not remaining.get('Versions') and not remaining.get('DeleteMarkers')
    else:
        with pytest.raises(RuntimeError if case == 'retention-partial' else ClientError):
            storage.purge(paths)
    storage.close()


def test_version_listing_handles_pagination_before_deletion():
    storage = adapter()
    key = PREFIXES[0] + 'file.jpg'
    with Stubber(storage.adapter.client()) as s3:
        s3.add_response('list_object_versions', {'IsTruncated': True, 'NextKeyMarker': key,
            'NextVersionIdMarker': 'v1', 'Versions': [{'Key': key, 'VersionId': 'v1'}]},
            {'Bucket': BUCKET, 'Prefix': PREFIXES[0]})
        s3.add_response('list_object_versions', {'IsTruncated': False, 'Versions': [{'Key': key, 'VersionId': 'v2'}]},
            {'Bucket': BUCKET, 'Prefix': PREFIXES[0], 'KeyMarker': key, 'VersionIdMarker': 'v1'})
        s3.add_response('delete_objects', {}, {'Bucket': BUCKET, 'Delete': {
            'Objects': [{'Key': key, 'VersionId': 'v1'}, {'Key': key, 'VersionId': 'v2'}], 'Quiet': True}})
        storage.purge(PREFIXES[:1])
        s3.assert_no_pending_responses()
    storage.close()
