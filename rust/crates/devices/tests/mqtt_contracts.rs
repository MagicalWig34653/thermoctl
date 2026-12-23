//! The recorded MQTT behaviour of Python, `contracts/mqtt/*.json`.

use serde_json::{Value, json};
use thermoctl_contracts::load;
use thermoctl_devices::{commands, discovery, topics};

fn text<'a>(input: &'a Value, key: &str) -> &'a str {
    input[key].as_str().expect("text in fixture")
}

fn check(name: &str, port: impl Fn(&str, &Value) -> Value) {
    let contract = load::<Value, Value>(name).expect("fixture");
    assert!(!contract.cases.is_empty());
    let wrong: Vec<String> = contract
        .cases
        .iter()
        .filter_map(|case| {
            let got = port(&case.name, &case.input);
            (got != case.expected).then(|| format!("{}: {got} != {}", case.name, case.expected))
        })
        .collect();
    assert!(wrong.is_empty(), "{}", wrong.join("\n"));
}

#[test]
fn commands_match() {
    check("mqtt/commands", |_, input| {
        let (topic, prefix) = (text(input, "topic"), text(input, "prefix"));
        let mut answer = json!({"addressed_to_us": commands::is_command(topic, prefix)});
        match commands::parse(topic, text(input, "payload").as_bytes(), prefix) {
            Ok(command) => answer["command"] = serde_json::to_value(command).expect("serialise"),
            Err(error) => answer["error"] = json!(error.to_string()),
        }
        answer
    });
}

#[test]
fn topics_match() {
    check("mqtt/topics", |name, input| {
        if name.starts_with("subscriptions") {
            let base = text(input, "base");
            json!({
                "subscriptions": topics::subscriptions(base),
                "command_subscriptions": commands::subscriptions(base),
                "network_map_request": topics::network_map_request_topic(base),
                "health_request": topics::health_request_topic(base),
                "health_response": topics::health_response_topic(base),
            })
        } else if name.starts_with("trim") {
            serde_json::to_value(topics::trim(text(input, "topic"), text(input, "base")))
                .expect("serialise")
        } else if name.starts_with("bridge_state") {
            json!({"reachable": topics::bridge_reachable(text(input, "payload").as_bytes())})
        } else {
            let prefix = text(input, "prefix");
            json!({"id": thermoctl_devices::identity::namespaced_device_id(prefix, text(input, "name"))})
        }
    });
}

#[test]
fn discovery_matches() {
    check("mqtt/discovery", |_, input| {
        let prefix = text(input, "prefix");
        let zone = || {
            (
                input["zone_id"].as_i64().expect("zone id"),
                text(input, "zone_name"),
            )
        };
        let number = |key: &str| text(input, key).parse().expect("decimal");
        let message = match text(input, "function") {
            "armed_discovery" => discovery::armed(prefix),
            "outdoor_discovery" => discovery::outdoor(prefix),
            function => {
                let (id, name) = zone();
                match function {
                    "zone_discovery" => discovery::zone(id, name, prefix),
                    "boost_discovery" => discovery::boost(id, name, prefix),
                    "cancel_override_discovery" => discovery::cancel_override(id, name, prefix),
                    "override_active_discovery" => discovery::override_active(id, name, prefix),
                    "window_temperature_detected_discovery" => {
                        discovery::window_temperature_detected(id, name, prefix)
                    }
                    "fault_notice_discovery" => discovery::fault_notice(id, name, prefix),
                    "window_alarm_discovery" => discovery::window_alarm(id, name, prefix),
                    "timestamp_discovery" => discovery::timestamp(
                        id,
                        name,
                        discovery::Moment::parse(text(input, "kind")).expect("kind"),
                        text(input, "label"),
                        prefix,
                    ),
                    "mode_discovery" => discovery::mode(
                        id,
                        name,
                        input["mode_id"].as_i64().expect("mode id"),
                        text(input, "mode_name"),
                        prefix,
                    ),
                    "parameter_discovery" => discovery::parameter(
                        id,
                        name,
                        discovery::Parameter {
                            name: text(input, "name"),
                            label: text(input, "label"),
                            minimum: number("minimum"),
                            maximum: number("maximum"),
                            step: number("step"),
                            unit: input["unit"].as_str(),
                        },
                        prefix,
                    ),
                    other => panic!("unknown function {other}"),
                }
            }
        };
        serde_json::to_value(message.expect("message")).expect("serialise")
    });
}
