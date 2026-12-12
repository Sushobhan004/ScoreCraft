import pytest
from django.test import override_settings


@pytest.fixture(autouse=True)
def _isolated_private_storage(tmp_path):
    storage_dir = tmp_path / "private_storage"
    storage_dir.mkdir(parents=True, exist_ok=True)
    with override_settings(PRIVATE_STORAGE_ROOT=storage_dir):
        yield
