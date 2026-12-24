//! The path, query and body of a request, checked field by field as pydantic does.

use thermoctl_devices::pyjson::Json;

use super::{Call, Refusal};
use crate::json::Value;
use crate::validate::{self, Checked, Errors, Loc, Problem};

/// Collects the errors of one request: path first, then the body in the order of the fields.
pub(super) struct Fields<'a> {
    errors: Errors,
    body: Option<&'a Value>,
    object: Option<&'a Value>,
}

impl<'a> Fields<'a> {
    pub fn new() -> Self {
        Self {
            errors: Errors::default(),
            body: None,
            object: None,
        }
    }

    pub fn path(&mut self, call: &'a Call, index: usize, name: &str) -> i64 {
        let text = call.path.get(index).cloned().unwrap_or_default();
        let value = Value::Str(text);
        match validate::integer(&value) {
            Ok(id) => id,
            Err(problem) => {
                let loc = [Loc::Name("path"), Loc::Name(name)];
                self.errors.push(&loc, problem, Some(&value));
                0
            }
        }
    }

    /// Takes the body, which has to be an object.
    pub fn object(&mut self, call: &'a Call) {
        self.body = call.body.as_ref();
        match self.body {
            None => {
                let missing = Problem::new("missing", "Field required");
                self.errors.push(&[Loc::Name("body")], missing, None);
            }
            Some(value @ Value::Object(_)) => self.object = Some(value),
            Some(value) => {
                self.errors
                    .push(&[Loc::Name("body")], not_an_object(), Some(value));
            }
        }
    }

    /// A required field.
    pub fn required<T>(
        &mut self,
        name: &str,
        check: impl FnOnce(&Value) -> Checked<T>,
    ) -> Option<T> {
        let object = self.object?;
        match object.get(name) {
            Some(value) => self.checked(name, value, check),
            None => {
                let missing = Problem::new("missing", "Field required");
                let loc = [Loc::Name("body"), Loc::Name(name)];
                self.errors.push(&loc, missing, Some(object));
                None
            }
        }
    }

    /// A field with a default.
    pub fn optional<T>(
        &mut self,
        name: &str,
        check: impl FnOnce(&Value) -> Checked<T>,
    ) -> Option<T> {
        let value = self.object?.get(name)?;
        self.checked(name, value, check)
    }

    /// A field that may be `null` or absent.
    pub fn nullable<T>(
        &mut self,
        name: &str,
        check: impl FnOnce(&Value) -> Checked<T>,
    ) -> Option<T> {
        let value = self.object?.get(name)?;
        if *value == Value::Null {
            return None;
        }
        self.checked(name, value, check)
    }

    /// A field the model accepts as anything.
    pub fn any(&self, name: &str) -> Option<&'a Value> {
        self.object?.get(name)
    }

    /// The value of a field unless it is absent or `null`.
    pub fn present(&mut self, name: &str) -> Option<&'a Value> {
        self.object?
            .get(name)
            .filter(|value| **value != Value::Null)
    }

    fn checked<T>(
        &mut self,
        name: &str,
        value: &Value,
        check: impl FnOnce(&Value) -> Checked<T>,
    ) -> Option<T> {
        match check(value) {
            Ok(value) => Some(value),
            Err(problem) => {
                let loc = [Loc::Name("body"), Loc::Name(name)];
                self.errors.push(&loc, problem, Some(value));
                None
            }
        }
    }

    /// The items of a list field.
    pub fn list(&mut self, name: &str, nullable: bool, required: bool) -> Option<&'a [Value]> {
        let object = self.object?;
        let Some(value) = object.get(name) else {
            if required {
                let missing = Problem::new("missing", "Field required");
                let loc = [Loc::Name("body"), Loc::Name(name)];
                self.errors.push(&loc, missing, Some(object));
            }
            return None;
        };
        match value {
            Value::Null if nullable => None,
            Value::List(items) => Some(items),
            other => {
                let problem = Problem::new("list_type", "Input should be a valid list");
                let loc = [Loc::Name("body"), Loc::Name(name)];
                self.errors.push(&loc, problem, Some(other));
                None
            }
        }
    }

    pub fn item_error(&mut self, loc: &[Loc<'_>], problem: Problem, input: &Value) {
        self.errors.push(loc, problem, Some(input));
    }

    /// The fields of a model with `extra="forbid"`, reported after the known ones.
    pub fn forbid_others(&mut self, known: &[&str]) {
        let Some(Value::Object(fields)) = self.object else {
            return;
        };
        for (name, value) in fields {
            if !known.contains(&name.as_str()) {
                let problem = Problem::new("extra_forbidden", "Extra inputs are not permitted");
                let loc = [Loc::Name("body"), Loc::Name(name)];
                self.errors.push(&loc, problem, Some(value));
            }
        }
    }

    pub fn finish(self) -> Result<(), Refusal> {
        if self.errors.is_empty() && !self.errors.unwritable {
            Ok(())
        } else {
            Err(Refusal::Invalid(self.errors))
        }
    }

    /// The value if nothing was wrong. A missing value without an error is a fault here.
    pub fn done<T>(self, value: Option<T>) -> Result<T, Refusal> {
        self.finish()?;
        value.ok_or(Refusal::Domain(thermoctl_domain::Error::Internal(
            "a field was not read",
        )))
    }
}

pub(super) fn not_an_object() -> Problem {
    Problem::new(
        "model_attributes_type",
        "Input should be a valid dictionary or object to extract fields from",
    )
}

pub(super) fn object(entries: Vec<(&str, Json)>) -> Json {
    Json::Object(
        entries
            .into_iter()
            .map(|(name, value)| (name.to_owned(), value))
            .collect(),
    )
}
