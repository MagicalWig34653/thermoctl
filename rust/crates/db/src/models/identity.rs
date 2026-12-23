//! `identity.py`, `credential.py`, `passkey.py`, `oauth.py` and the permission list.

use jiff::civil::DateTime;

use crate::table::table;
use crate::value::{Sql, utcnow};

table! {
    User = "user", key(id), on_update(), secret(password_hash),
    required {
        username: String => Sql::Varchar(64),
        display_name: String => Sql::Varchar(128),
        password_hash: String => Sql::Varchar(255),
    }
    defaulted {
        id: i64 => Sql::Integer, = 0;
        is_active: bool => Sql::Boolean, = true;
        created_at: DateTime => Sql::DateTime, = utcnow();
        last_login_at: Option<DateTime> => Sql::DateTime, = None;
    }
}

table! {
    AccessGroup = "access_group", key(id), on_update(), secret(),
    required { name: String => Sql::Varchar(64), }
    defaulted {
        id: i64 => Sql::Integer, = 0;
        description: Option<String> => Sql::Varchar(255), = None;
        is_builtin: bool => Sql::Boolean, = false;
        ui_profile: String => Sql::Varchar(16), = "admin".to_owned();
    }
}

table! {
    UserAccessGroup = "user_access_group", key(user_id, access_group_id), on_update(), secret(),
    required {
        user_id: i64 => Sql::Integer,
        access_group_id: i64 => Sql::Integer,
    }
    defaulted {}
}

table! {
    /// `zone_id` `None` means plant-wide.
    GroupPermission = "group_permission", key(id), on_update(), secret(),
    required {
        access_group_id: i64 => Sql::Integer,
        permission_id: i64 => Sql::Integer,
    }
    defaulted {
        id: i64 => Sql::Integer, = 0;
        zone_id: Option<i64> => Sql::Integer, = None;
    }
}

table! {
    Session = "session", key(id), on_update(), secret(token_hash),
    required {
        user_id: i64 => Sql::Integer,
        token_hash: String => Sql::Varchar(64),
        expires_at: DateTime => Sql::DateTime,
    }
    defaulted {
        id: i64 => Sql::Integer, = 0;
        created_at: DateTime => Sql::DateTime, = utcnow();
        last_seen_at: DateTime => Sql::DateTime, = utcnow();
        revoked_at: Option<DateTime> => Sql::DateTime, = None;
        user_agent: Option<String> => Sql::Varchar(255), = None;
        ip_address: Option<String> => Sql::Varchar(45), = None;
    }
}

table! {
    ApiToken = "api_token", key(id), on_update(), secret(token_hash),
    required {
        user_id: i64 => Sql::Integer,
        name: String => Sql::Varchar(128),
        prefix: String => Sql::Varchar(16),
        token_hash: String => Sql::Varchar(64),
    }
    defaulted {
        id: i64 => Sql::Integer, = 0;
        created_at: DateTime => Sql::DateTime, = utcnow();
        expires_at: Option<DateTime> => Sql::DateTime, = None;
        last_used_at: Option<DateTime> => Sql::DateTime, = None;
        revoked_at: Option<DateTime> => Sql::DateTime, = None;
        is_kiosk: bool => Sql::Boolean, = false;
        source: String => Sql::Varchar(16), = "bearer".to_owned();
        oauth_client_id: Option<i64> => Sql::Integer, = None;
    }
}

table! {
    ApiTokenPermission = "api_token_permission", key(id), on_update(), secret(),
    required {
        api_token_id: i64 => Sql::Integer,
        permission_id: i64 => Sql::Integer,
    }
    defaulted {
        id: i64 => Sql::Integer, = 0;
        zone_id: Option<i64> => Sql::Integer, = None;
    }
}

table! {
    SetupToken = "setup_token", key(id), on_update(), secret(token_hash),
    required { token_hash: String => Sql::Varchar(64), }
    defaulted {
        id: i64 => Sql::Integer, = 0;
        created_at: DateTime => Sql::DateTime, = utcnow();
        consumed_at: Option<DateTime> => Sql::DateTime, = None;
    }
}

table! {
    UserPasskey = "user_passkey", key(id), on_update(), secret(),
    required {
        user_id: i64 => Sql::Integer,
        credential_id: String => Sql::Varchar(255),
        public_key: String => Sql::Text,
        label: String => Sql::Varchar(120),
    }
    defaulted {
        id: i64 => Sql::Integer, = 0;
        sign_count: i64 => Sql::Integer, = 0;
        created_at: DateTime => Sql::DateTime, = utcnow();
        last_used_at: Option<DateTime> => Sql::DateTime, = None;
    }
}

table! {
    PasskeyChallenge = "passkey_challenge", key(id), on_update(), secret(challenge),
    required {
        challenge: String => Sql::Varchar(255),
        ceremony: String => Sql::Varchar(16),
    }
    defaulted {
        id: i64 => Sql::Integer, = 0;
        user_id: Option<i64> => Sql::Integer, = None;
        created_at: DateTime => Sql::DateTime, = utcnow();
    }
}

table! {
    OauthClient = "oauth_client", key(id), on_update(), secret(),
    required {
        client_id: String => Sql::Varchar(64),
        name: String => Sql::Varchar(128),
    }
    defaulted {
        id: i64 => Sql::Integer, = 0;
        created_at: DateTime => Sql::DateTime, = utcnow();
        last_used_at: Option<DateTime> => Sql::DateTime, = None;
    }
}

table! {
    OauthRedirectUri = "oauth_redirect_uri", key(id), on_update(), secret(),
    required {
        client_id: i64 => Sql::Integer,
        uri: String => Sql::Varchar(512),
    }
    defaulted { id: i64 => Sql::Integer, = 0; }
}

table! {
    OauthAuthorizationRequest = "oauth_authorization_request", key(id), on_update(),
    secret(request_hash, state),
    required {
        request_hash: String => Sql::Varchar(64),
        client_id: i64 => Sql::Integer,
        redirect_uri: String => Sql::Varchar(1024),
        code_challenge: String => Sql::Varchar(128),
        resource: String => Sql::Varchar(1024),
        expires_at: DateTime => Sql::DateTime,
    }
    defaulted {
        id: i64 => Sql::Integer, = 0;
        state: Option<String> => Sql::Varchar(512), = None;
        scope_preset: Option<String> => Sql::Varchar(32), = None;
        created_at: DateTime => Sql::DateTime, = utcnow();
        consumed_at: Option<DateTime> => Sql::DateTime, = None;
    }
}

table! {
    OauthAuthorizationCode = "oauth_authorization_code", key(id), on_update(), secret(code_hash),
    required {
        code_hash: String => Sql::Varchar(64),
        client_id: i64 => Sql::Integer,
        user_id: i64 => Sql::Integer,
        redirect_uri: String => Sql::Varchar(1024),
        code_challenge: String => Sql::Varchar(128),
        resource: String => Sql::Varchar(1024),
        expires_at: DateTime => Sql::DateTime,
    }
    defaulted {
        id: i64 => Sql::Integer, = 0;
        consumed_at: Option<DateTime> => Sql::DateTime, = None;
    }
}

table! {
    OauthCodePermission = "oauth_code_permission", key(id), on_update(), secret(),
    required {
        code_id: i64 => Sql::Integer,
        permission_id: i64 => Sql::Integer,
    }
    defaulted {
        id: i64 => Sql::Integer, = 0;
        zone_id: Option<i64> => Sql::Integer, = None;
    }
}

table! {
    OauthRefreshToken = "oauth_refresh_token", key(id), on_update(), secret(token_hash),
    required {
        token_hash: String => Sql::Varchar(64),
        family: String => Sql::Varchar(32),
        client_id: i64 => Sql::Integer,
        user_id: i64 => Sql::Integer,
        expires_at: DateTime => Sql::DateTime,
    }
    defaulted {
        id: i64 => Sql::Integer, = 0;
        api_token_id: Option<i64> => Sql::Integer, = None;
        created_at: DateTime => Sql::DateTime, = utcnow();
        replaced_by_id: Option<i64> => Sql::Integer, = None;
        revoked_at: Option<DateTime> => Sql::DateTime, = None;
    }
}

table! {
    Permission = "permission", key(id), on_update(), secret(),
    required {
        code: String => Sql::Varchar(64),
        description: String => Sql::Varchar(255),
        is_zone_scoped: bool => Sql::Boolean,
    }
    defaulted { id: i64 => Sql::Integer, = 0; }
}
