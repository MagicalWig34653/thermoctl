//! The environment of the process (`thermoctl/config.py`): the same names, defaults and refusals.
//! Settings of the web adapters are not read here.

use std::collections::BTreeMap;
use std::net::Ipv6Addr;
use std::path::PathBuf;
use std::str::FromStr;

use thermoctl_devices::identity::external_device_prefix;
use thermoctl_devices::secret::Secret;

pub const DEFAULT_MEROSS_API_BASE: &str = "https://iotx-eu.meross.com";
const PREFIX: &str = "thermoctl_";

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum LogFormat {
    Json,
    Text,
}

#[derive(Debug, Clone)]
pub struct External {
    pub host: String,
    pub port: u16,
    pub tls: bool,
    pub ca_cert: Option<PathBuf>,
    pub username: Option<String>,
    pub password: Option<Secret>,
    pub password_file: Option<PathBuf>,
    pub client_id: String,
    pub base_topic: String,
    pub devices: Vec<String>,
    pub allow_switching: bool,
}

impl External {
    /// Identities of its devices are reserved per source.
    pub fn device_prefix(&self) -> String {
        external_device_prefix(&self.host, self.port, &self.base_topic)
    }
}

#[derive(Debug, Clone)]
pub struct Config {
    pub database_url: Secret,
    pub gateway_health_port: Option<u16>,
    pub gateway_health_window_seconds: i64,
    pub gateway_health_require_local_zigbee: bool,
    pub log_level: crate::log::Level,
    pub log_format: LogFormat,
    pub loop_monitor_enabled: bool,
    pub mqtt_enabled: bool,
    pub mqtt_host: Option<String>,
    pub mqtt_port: u16,
    pub mqtt_tls: bool,
    pub mqtt_username: Option<String>,
    pub mqtt_password: Option<Secret>,
    pub mqtt_client_id: String,
    pub mqtt_base_topic: String,
    pub mqtt_prefix: String,
    pub mqtt_ca_cert: Option<PathBuf>,
    pub external: Option<External>,
    pub fleet_zigbee_snapshot: Option<PathBuf>,
    pub meross_api_base: String,
    pub meross_email: Option<String>,
    pub meross_password: Option<Secret>,
    pub notify_webhook: Option<Secret>,
    pub notify_webhook_token: Option<Secret>,
    pub instance_id: Option<String>,
    /// Not Python's: where the forecast is fetched, so tests never leave the machine.
    pub forecast_url: Option<String>,
}

/// Names the setting and what is wrong with it, never its value.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ConfigError(pub String);

impl std::fmt::Display for ConfigError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(&self.0)
    }
}

impl std::error::Error for ConfigError {}

/// Lower-cased names: pydantic matches them without regard to case.
struct Source(BTreeMap<String, String>);

impl Source {
    fn text(&self, name: &str) -> Option<&str> {
        self.0.get(&format!("{PREFIX}{name}")).map(String::as_str)
    }

    fn owned(&self, name: &str) -> Option<String> {
        self.text(name).map(str::to_owned)
    }

    fn or(&self, name: &str, default: &str) -> String {
        self.text(name).unwrap_or(default).to_owned()
    }

    fn secret(&self, name: &str) -> Option<Secret> {
        self.text(name).map(Secret::new)
    }

    fn path(&self, name: &str) -> Option<PathBuf> {
        self.text(name).map(PathBuf::from)
    }

    fn invalid(name: &str, what: &str) -> ConfigError {
        ConfigError(format!("THERMOCTL_{}: {what}", name.to_ascii_uppercase()))
    }

    fn boolean(&self, name: &str, default: bool) -> Result<bool, ConfigError> {
        let Some(text) = self.text(name) else {
            return Ok(default);
        };
        match text.to_ascii_lowercase().as_str() {
            "1" | "on" | "t" | "true" | "y" | "yes" => Ok(true),
            "0" | "off" | "f" | "false" | "n" | "no" => Ok(false),
            _ => Err(Self::invalid(name, "not a truth value")),
        }
    }

    fn number<T: FromStr>(&self, name: &str) -> Result<Option<T>, ConfigError> {
        self.text(name)
            .map(|text| {
                text.trim()
                    .parse()
                    .map_err(|_| Self::invalid(name, "not a number in range"))
            })
            .transpose()
    }

    fn port(&self, name: &str) -> Result<Option<u16>, ConfigError> {
        let port = self.number::<u16>(name)?;
        if port == Some(0) {
            return Err(Self::invalid(name, "not a number in range"));
        }
        Ok(port)
    }
}

/// `KEY=value` lines as the `.env` of the Python service: comments, `export`, quotes.
pub fn parse_env_file(text: &str) -> Vec<(String, String)> {
    text.lines()
        .filter_map(|line| {
            let line = line.trim_start();
            let line = line.strip_prefix("export ").unwrap_or(line);
            if line.starts_with('#') {
                return None;
            }
            let (name, value) = line.split_once('=')?;
            let value = value.trim();
            let quoted = ['"', '\''].into_iter().find_map(|quote| {
                let rest = value.strip_prefix(quote)?;
                rest.find(quote).map(|end| rest[..end].to_owned())
            });
            let value = quoted.unwrap_or_else(|| match value.find(" #") {
                Some(at) => value[..at].trim_end().to_owned(),
                None => value.to_owned(),
            });
            Some((name.trim().to_owned(), value))
        })
        .collect()
}

fn external(source: &Source, mqtt_client_id: &str) -> Result<Option<External>, ConfigError> {
    let base_topic = source
        .or("z2m_external_base_topic", "zigbee2mqtt")
        .trim_matches('/')
        .to_owned();
    if base_topic.is_empty() || base_topic.contains(['+', '#', '\0']) {
        return Err(Source::invalid(
            "z2m_external_base_topic",
            "Basis-Topic ohne MQTT-Platzhalter angeben",
        ));
    }
    let devices: Vec<String> = match source.text("z2m_external_devices") {
        None => Vec::new(),
        Some(text) => serde_json::from_str(text)
            .map_err(|_| Source::invalid("z2m_external_devices", "a JSON list of names"))?,
    };
    let mut unique: Vec<String> = Vec::new();
    for name in devices {
        if name.trim().is_empty()
            || name.chars().count() > 128
            || name == "bridge"
            || name.contains(['/', '+', '#', '\0'])
        {
            return Err(Source::invalid(
                "z2m_external_devices",
                "Gerätenamen mit bis zu 128 Zeichen ohne '/' oder MQTT-Platzhalter angeben",
            ));
        }
        if !unique.contains(&name) {
            unique.push(name);
        }
    }
    let port = source.port("z2m_external_port")?.unwrap_or(1883);
    let tls = source.boolean("z2m_external_tls", false)?;
    let allow_switching = source.boolean("z2m_external_allow_switching", false)?;
    let Some(host) = source
        .text("z2m_external_host")
        .map(str::trim)
        .filter(|host| !host.is_empty())
    else {
        return Ok(None);
    };
    let allowed = |c: char| c.is_ascii_alphanumeric() || "._:%-".contains(c);
    if !host.chars().all(allowed) || (host.contains(':') && host.parse::<Ipv6Addr>().is_err()) {
        return Err(Source::invalid(
            "z2m_external_host",
            "Hostnamen oder IP-Adresse ohne URL oder Zugangsdaten angeben",
        ));
    }
    Ok(Some(External {
        host: host.to_owned(),
        port,
        tls,
        ca_cert: source.path("z2m_external_ca_cert"),
        username: source.owned("z2m_external_username"),
        password: source.secret("z2m_external_password"),
        password_file: source.path("z2m_external_password_file"),
        client_id: source
            .owned("z2m_external_client_id")
            .filter(|id| !id.is_empty())
            .unwrap_or_else(|| format!("{mqtt_client_id}-z2m")),
        base_topic,
        devices: unique,
        allow_switching,
    }))
}

impl Config {
    /// `file` is the content of the `.env` file, which the environment overrides.
    pub fn from_vars(
        vars: impl IntoIterator<Item = (String, String)>,
        file: Option<&str>,
    ) -> Result<Self, ConfigError> {
        let mut all = BTreeMap::new();
        for (name, value) in parse_env_file(file.unwrap_or_default())
            .into_iter()
            .chain(vars)
        {
            all.insert(name.to_ascii_lowercase(), value);
        }
        let source = Source(all);
        let database_url = source
            .secret("database_url")
            .ok_or_else(|| Source::invalid("database_url", "is required"))?;
        // The web adapters sign with it; a service that starts without it in one language and
        // not in the other would hide a broken installation.
        if source
            .text("secret_key")
            .is_none_or(|key| key.chars().count() < 32)
        {
            return Err(Source::invalid(
                "secret_key",
                "is required with at least 32 characters",
            ));
        }
        let window = source
            .number::<i64>("gateway_health_window_seconds")?
            .unwrap_or(600);
        if window < 1 {
            return Err(Source::invalid(
                "gateway_health_window_seconds",
                "not a number in range",
            ));
        }
        let mqtt_client_id = source.or("mqtt_client_id", "thermoctl");
        let external = external(&source, &mqtt_client_id)?;
        let mqtt_enabled = source.boolean("mqtt_enabled", false)?;
        let mqtt_prefix = source.or("mqtt_prefix", "thermoctl");
        if mqtt_enabled && let Some(external) = &external {
            let prefix = mqtt_prefix.trim_matches('/');
            let base = &external.base_topic;
            if !prefix.is_empty()
                && (prefix == base
                    || base.starts_with(&format!("{prefix}/"))
                    || prefix.starts_with(&format!("{base}/")))
            {
                return Err(ConfigError(
                    "Externes Basis-Topic und THERMOCTL_MQTT_PREFIX überlappen".to_owned(),
                ));
            }
        }
        let level = source.or("log_level", "INFO");
        let log_level = crate::log::Level::parse(&level)
            .ok_or_else(|| Source::invalid("log_level", "unknown level"))?;
        Ok(Self {
            database_url,
            gateway_health_port: source.port("gateway_health_port")?,
            gateway_health_window_seconds: window,
            gateway_health_require_local_zigbee: source
                .boolean("gateway_health_require_local_zigbee", true)?,
            log_level,
            log_format: match source.or("log_format", "json").as_str() {
                "json" => LogFormat::Json,
                _ => LogFormat::Text,
            },
            loop_monitor_enabled: source.boolean("loop_monitor_enabled", true)?,
            mqtt_enabled,
            mqtt_host: source.owned("mqtt_host"),
            mqtt_port: source.port("mqtt_port")?.unwrap_or(1883),
            mqtt_tls: source.boolean("mqtt_tls", false)?,
            mqtt_username: source.owned("mqtt_username"),
            mqtt_password: source.secret("mqtt_password"),
            mqtt_client_id,
            mqtt_base_topic: source.or("mqtt_base_topic", "zigbee2mqtt"),
            mqtt_prefix,
            mqtt_ca_cert: source.path("mqtt_ca_cert"),
            external,
            fleet_zigbee_snapshot: source.path("fleet_zigbee_snapshot"),
            meross_api_base: source.or("meross_api_base", DEFAULT_MEROSS_API_BASE),
            meross_email: source.owned("meross_email"),
            meross_password: source.secret("meross_password"),
            notify_webhook: source.secret("notify_webhook"),
            notify_webhook_token: source.secret("notify_webhook_token"),
            instance_id: source.owned("instance_id").filter(|id| !id.is_empty()),
            forecast_url: source.owned("forecast_url"),
        })
    }

    /// The environment of this process and the `.env` file `THERMOCTL_ENV_FILE` names
    /// (empty: none).
    pub fn load() -> Result<Self, ConfigError> {
        let vars: Vec<(String, String)> = std::env::vars_os()
            .filter_map(|(name, value)| Some((name.into_string().ok()?, value.into_string().ok()?)))
            .collect();
        let path = vars
            .iter()
            .find(|(name, _)| name.eq_ignore_ascii_case("THERMOCTL_ENV_FILE"))
            .map_or(".env", |(_, value)| value.as_str());
        let file = if path.is_empty() {
            None
        } else {
            std::fs::read_to_string(path).ok()
        };
        Self::from_vars(vars.clone(), file.as_deref())
    }

    /// The connection string for log output, without the password.
    pub fn sanitized_database_url(&self) -> String {
        sanitized(self.database_url.expose())
    }
}

fn sanitized(url: &str) -> String {
    let Some((scheme, rest)) = url.split_once("://") else {
        return "***".to_owned();
    };
    let authority = rest.split(['/', '?']).next().unwrap_or_default();
    // A password may contain `@`: the host begins after the last one.
    let Some((credentials, _)) = authority.rsplit_once('@') else {
        return url.to_owned();
    };
    let Some((user, _)) = credentials.split_once(':') else {
        return url.to_owned();
    };
    format!("{scheme}://{user}:***{}", &rest[credentials.len()..])
}

#[cfg(test)]
mod tests {
    use super::*;

    fn load(vars: &[(&str, &str)]) -> Result<Config, ConfigError> {
        let base = [
            ("THERMOCTL_DATABASE_URL", "sqlite:///x.db"),
            ("THERMOCTL_SECRET_KEY", "0123456789012345678901234567890123"),
        ];
        Config::from_vars(
            base.iter()
                .chain(vars)
                .map(|(k, v)| ((*k).to_owned(), (*v).to_owned())),
            None,
        )
    }

    #[test]
    fn defaults_are_those_of_python() {
        let config = load(&[]).unwrap();
        assert!(!config.mqtt_enabled);
        assert_eq!(config.mqtt_port, 1883);
        assert_eq!(config.mqtt_client_id, "thermoctl");
        assert_eq!(config.mqtt_base_topic, "zigbee2mqtt");
        assert_eq!(config.mqtt_prefix, "thermoctl");
        assert_eq!(config.gateway_health_port, None);
        assert_eq!(config.gateway_health_window_seconds, 600);
        assert!(config.external.is_none());
        assert_eq!(config.meross_api_base, DEFAULT_MEROSS_API_BASE);
    }

    #[test]
    fn database_and_key_are_required() {
        assert!(Config::from_vars([], None).is_err());
        assert!(load(&[("THERMOCTL_SECRET_KEY", "short")]).is_err());
    }

    #[test]
    fn the_environment_overrides_the_file() {
        let config = Config::from_vars(
            [("THERMOCTL_MQTT_HOST".to_owned(), "from-env".to_owned())],
            Some(
                "# comment\nexport THERMOCTL_DATABASE_URL='sqlite:///f.db'\n\
                 THERMOCTL_SECRET_KEY=\"0123456789012345678901234567890123\"\n\
                 THERMOCTL_MQTT_HOST=from-file\nthermoctl_mqtt_port=1884 # here\n",
            ),
        )
        .unwrap();
        assert_eq!(config.mqtt_host.as_deref(), Some("from-env"));
        assert_eq!(config.mqtt_port, 1884);
        assert_eq!(config.database_url.expose(), "sqlite:///f.db");
    }

    #[test]
    fn refusals() {
        for vars in [
            [("THERMOCTL_MQTT_ENABLED", "perhaps")],
            [("THERMOCTL_MQTT_PORT", "0")],
            [("THERMOCTL_Z2M_EXTERNAL_DEVICES", "[\"a/b\"]")],
            [("THERMOCTL_Z2M_EXTERNAL_BASE_TOPIC", "a/#")],
        ] {
            assert!(load(&vars).is_err(), "{vars:?}");
        }
        assert!(load(&[("THERMOCTL_Z2M_EXTERNAL_HOST", "http://x")]).is_err());
        assert!(
            load(&[
                ("THERMOCTL_MQTT_ENABLED", "true"),
                ("THERMOCTL_Z2M_EXTERNAL_HOST", "broker"),
                ("THERMOCTL_Z2M_EXTERNAL_BASE_TOPIC", "thermoctl/z2m"),
            ])
            .is_err()
        );
    }

    #[test]
    fn the_password_of_the_database_is_not_logged() {
        assert_eq!(
            sanitized("mysql+pymysql://user:p@ss@db/x"),
            "mysql+pymysql://user:***@db/x"
        );
        assert_eq!(sanitized("sqlite:////data/t.db"), "sqlite:////data/t.db");
    }
}
