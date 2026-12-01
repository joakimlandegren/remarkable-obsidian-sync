import base64
import pytest
from native_checkbox_mapping import Refused
try:
    from task_publication import expected_result,validate_snapshot
except ImportError:
    def expected_result(*args):raise AssertionError('durable publication boundary missing')
    def validate_snapshot(*args):raise AssertionError('durable publication boundary missing')

def test_exact_member_names_are_not_interchangeable():
    with pytest.raises(Refused):validate_snapshot({'members':{'renamed':'bytes'}})

def test_publication_requires_snapshot_not_just_page_hash():
    with pytest.raises(Refused):expected_result({'members':{}},'doc','page',b'new')
