use std::collections::BTreeSet;

/// A permission code and the zone it holds for; `None` is the whole plant.
pub type Grant = (String, Option<i64>);

/// Which half of the interface somebody sees. Not a permission (`domain/ui_profile.py`).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub enum UiProfile {
    #[default]
    Admin,
    Tenant,
}

impl UiProfile {
    pub fn code(self) -> &'static str {
        match self {
            Self::Admin => "admin",
            Self::Tenant => "tenant",
        }
    }

    /// Unknown values are `Admin`: the profile grants nothing, permissions decide.
    pub fn parse(value: Option<&str>) -> Self {
        match value {
            Some("tenant") => Self::Tenant,
            _ => Self::Admin,
        }
    }

    /// `Tenant` only for somebody in at least one group whose groups are all tenant groups.
    pub fn combined(profiles: impl IntoIterator<Item = Self>) -> Self {
        let mut combined = Self::Admin;
        for profile in profiles {
            if profile == Self::Admin {
                return Self::Admin;
            }
            combined = Self::Tenant;
        }
        combined
    }
}

/// Who is acting, a user or a token, with what they effectively may do.
///
/// Made only by [`crate::authz`] from the database; `new` is for a caller without one (tests).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Principal {
    pub user_id: i64,
    pub token_id: Option<i64>,
    pub grants: BTreeSet<Grant>,
    pub ui_profile: UiProfile,
}

impl Principal {
    pub fn new(user_id: i64, grants: impl IntoIterator<Item = Grant>) -> Self {
        Self {
            user_id,
            token_id: None,
            grants: grants.into_iter().collect(),
            ui_profile: UiProfile::Admin,
        }
    }
}
