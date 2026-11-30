import pytest

from tests.test_tools_env_nach_addon import werkzeug


@pytest.mark.parametrize(("value", "yaml_value"), [
    ("on", "true"), ("off", "false"), ("ON", "false"),
])
def test_matter_bridge_is_converted_to_a_yaml_boolean(value: str, yaml_value: str) -> None:
    options, _ = werkzeug.addon_optionen({"THERMOCTL_MATTER_BRIDGE": value})
    assert werkzeug.als_yaml(options) == f"matter_bridge: {yaml_value}\n"
