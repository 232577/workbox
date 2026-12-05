import json

import pytest

from workbox.team_delivery.operation_profile import (
    SiteOperationProfileError, default_profile, load_profile, parse_profile,
)


def test_absent_file_preserves_legacy_and_custom_profile_can_only_remove_actions(tmp_path):
    path = tmp_path / 'layout.json'
    assert load_profile(path) == default_profile()
    path.write_text(json.dumps({'version': 1, 'locators': {'materialList': 'work-items-v2'},
                               'allowed_actions': ['reveal']}), encoding='utf-8')
    layout = load_profile(path)
    assert layout.locators['materialList'] == 'work-items-v2'
    assert layout.locators['materialPager'] == 'matPager'
    assert layout.permits('snapshot') and layout.permits('reveal')
    assert not layout.permits('complete-material') and not layout.permits('inject-script')


@pytest.mark.parametrize('data', [
    b'',
    b'{"version":1,"version":1}',
    b'{"version":true}',
    b'{"version":1,"origin":"https://other.example/"}',
    b'{"version":1,"locators":{"refreshButton":"#foo,button"}}',
    b'{"version":1,"locators":{"materialList":"matPager"}}',
    b'{"version":1,"allowed_actions":["delete-any"]}',
    b'{"version":1,"allowed_actions":["reveal","reveal"]}',
    b' ' * 8200,
])
def test_invalid_configuration_never_silently_restores_permissions(data):
    with pytest.raises(SiteOperationProfileError):
        parse_profile(data)
