//! One row struct per table, in modules named like `thermoctl/db/models/`. The column names and
//! the values `new` fills in are those of the SQLAlchemy models.

mod dashboard;
mod device;
mod identity;
mod metering;
mod operations;
mod sensor_failure;
mod state;
mod zone;

pub use dashboard::*;
pub use device::*;
pub use identity::*;
pub use metering::*;
pub use operations::*;
pub use sensor_failure::*;
pub use state::*;
pub use zone::*;

/// Calls `$each::<T>(args..)` for every row type.
#[macro_export]
macro_rules! for_each_table {
    ($each:ident ($($args:tt)*)) => {{
        use $crate::models::*;
        $crate::for_each_table!(@call $each ($($args)*):
            User AccessGroup UserAccessGroup GroupPermission Session ApiToken ApiTokenPermission
            SetupToken UserPasskey PasskeyChallenge OauthClient OauthRedirectUri
            OauthAuthorizationRequest OauthAuthorizationCode OauthCodePermission
            OauthRefreshToken Permission
            DashboardLayout DashboardSection DashboardTile DashboardTemplate
            DashboardTemplateSection DashboardTemplateTile MapLayout MapLayoutNode
            MapLayoutDefault MapLayoutDefaultNode
            Device DeviceCapabilityLink ZoneDevice ZoneTemperatureSource ControllerBinding
            DeviceProperty DevicePropertyValue ControllerChannel Measurement DeviceHealth
            ControlProbe
            MeterPoint Meter MeterReading MeterDay MeterMonth
            Setting ClusterClaim AuditEvent ChangeLog ChangeLogField IntegrationFunction
            IntegrationFunctionZone SchemaRollbackCompatibility OperatingMode Integration
            DeviceCapability DeviceRole SensorStatus ControllerCommand ChannelKind ActorSource
            CommandOutcome
            SensorFailureProfile SensorFailureCurvePoint SensorFailureEpisode
            ZoneSensorFailureState ActuatorEmergencyState ActuatorDecision
            SensorFailureSourceComparison
            ZoneState PiManualRequest ShadowDecision DeviceCommand
            SetpointMode Zone ZoneSetpoint SchedulePoint ZoneOverride Vacation Absence
        )
    }};
    (@call $each:ident $args:tt: $($table:ident)*) => {{
        $($crate::for_each_table!(@one $each $args $table);)*
    }};
    (@one $each:ident ($($args:tt)*) $table:ident) => { $each::<$table>($($args)*) };
}
