//! `dashboard.py` and `map_layout.py`.

use jiff::civil::DateTime;

use crate::table::table;
use crate::value::{Sql, utcnow};

table! {
    DashboardLayout = "dashboard_layout", key(user_id), on_update(), secret(),
    required {
        user_id: i64 => Sql::Integer,
        version: i64 => Sql::Integer,
        customized: bool => Sql::Boolean,
    }
    defaulted { updated_at: DateTime => Sql::DateTime, = utcnow(); }
}

table! {
    DashboardSection = "dashboard_section", key(id), on_update(), secret(),
    required {
        user_id: i64 => Sql::Integer,
        position: i64 => Sql::Integer,
        title: String => Sql::Varchar(80),
    }
    defaulted { id: i64 => Sql::Integer, = 0; }
}

table! {
    DashboardTile = "dashboard_tile", key(id), on_update(), secret(),
    required {
        section_id: i64 => Sql::Integer,
        position: i64 => Sql::Integer,
        kind: String => Sql::Varchar(16),
        title: String => Sql::Varchar(80),
        period_days: i64 => Sql::Integer,
        width: i64 => Sql::Integer,
        note: String => Sql::Text,
    }
    defaulted {
        id: i64 => Sql::Integer, = 0;
        zone_id: Option<i64> => Sql::Integer, = None;
        metric: Option<String> => Sql::Varchar(16), = None;
        destination: Option<String> => Sql::Varchar(16), = None;
        show_pi: bool => Sql::Boolean, = false;
    }
}

table! {
    DashboardTemplate = "dashboard_template", key(id), on_update(), secret(),
    required { name: String => Sql::Varchar(80), }
    defaulted {
        id: i64 => Sql::Integer, = 0;
        updated_at: DateTime => Sql::DateTime, = utcnow();
    }
}

table! {
    DashboardTemplateSection = "dashboard_template_section", key(id), on_update(), secret(),
    required {
        template_id: i64 => Sql::Integer,
        position: i64 => Sql::Integer,
        title: String => Sql::Varchar(80),
    }
    defaulted { id: i64 => Sql::Integer, = 0; }
}

table! {
    DashboardTemplateTile = "dashboard_template_tile", key(id), on_update(), secret(),
    required {
        section_id: i64 => Sql::Integer,
        position: i64 => Sql::Integer,
        kind: String => Sql::Varchar(16),
        title: String => Sql::Varchar(80),
        period_days: i64 => Sql::Integer,
        width: i64 => Sql::Integer,
        note: String => Sql::Text,
    }
    defaulted {
        id: i64 => Sql::Integer, = 0;
        zone_id: Option<i64> => Sql::Integer, = None;
        metric: Option<String> => Sql::Varchar(16), = None;
        destination: Option<String> => Sql::Varchar(16), = None;
        show_pi: bool => Sql::Boolean, = false;
    }
}

table! {
    MapLayout = "map_layout", key(user_id), on_update(), secret(),
    required {
        user_id: i64 => Sql::Integer,
        version: i64 => Sql::Integer,
        customized: bool => Sql::Boolean,
    }
    defaulted {
        view_x: Option<f64> => Sql::Float, = None;
        view_y: Option<f64> => Sql::Float, = None;
        view_k: Option<f64> => Sql::Float, = None;
        updated_at: DateTime => Sql::DateTime, = utcnow();
    }
}

table! {
    MapLayoutNode = "map_layout_node", key(id), on_update(), secret(),
    required {
        user_id: i64 => Sql::Integer,
        node_key: String => Sql::Varchar(32),
        collapsed: bool => Sql::Boolean,
    }
    defaulted {
        id: i64 => Sql::Integer, = 0;
        x: Option<f64> => Sql::Float, = None;
        y: Option<f64> => Sql::Float, = None;
    }
}

table! {
    MapLayoutDefault = "map_layout_default", key(id), on_update(), secret(),
    required {
        version: i64 => Sql::Integer,
        customized: bool => Sql::Boolean,
    }
    defaulted {
        id: i64 => Sql::Integer, = 1;
        view_x: Option<f64> => Sql::Float, = None;
        view_y: Option<f64> => Sql::Float, = None;
        view_k: Option<f64> => Sql::Float, = None;
        updated_at: DateTime => Sql::DateTime, = utcnow();
    }
}

table! {
    MapLayoutDefaultNode = "map_layout_default_node", key(id), on_update(), secret(),
    required {
        node_key: String => Sql::Varchar(32),
        collapsed: bool => Sql::Boolean,
    }
    defaulted {
        id: i64 => Sql::Integer, = 0;
        x: Option<f64> => Sql::Float, = None;
        y: Option<f64> => Sql::Float, = None;
    }
}
