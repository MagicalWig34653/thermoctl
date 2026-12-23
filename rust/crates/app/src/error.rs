use thermoctl_control::config::InvalidConfiguration;

#[derive(Debug)]
pub enum AppError {
    Database(thermoctl_db::Error),
    /// A row holds something no rule of this code is defined for.
    Data(String),
}

impl AppError {
    pub fn data(message: impl Into<String>) -> Self {
        Self::Data(message.into())
    }
}

impl std::fmt::Display for AppError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::Database(error) => error.fmt(f),
            Self::Data(message) => f.write_str(message),
        }
    }
}

impl std::error::Error for AppError {}

impl From<thermoctl_db::Error> for AppError {
    fn from(error: thermoctl_db::Error) -> Self {
        Self::Database(error)
    }
}

impl From<InvalidConfiguration> for AppError {
    fn from(error: InvalidConfiguration) -> Self {
        Self::Data(error.to_string())
    }
}

pub type Result<T> = std::result::Result<T, AppError>;
