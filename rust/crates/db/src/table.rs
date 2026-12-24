//! Typed rows and the statements on them.

use std::marker::PhantomData;

use crate::conn::Tx;
use crate::error::{Error, Result};
use crate::value::{Column, Value, utcnow};

/// One table. Implemented by the row structs in [`crate::models`].
pub trait Table: Sized + Clone + Send + Sync {
    const NAME: &'static str;
    const COLUMNS: &'static [Column];
    const PRIMARY_KEY: &'static [&'static str];
    /// Columns SQLAlchemy sets to the current time on every update (`onupdate=utcnow`).
    const ON_UPDATE: &'static [&'static str];
    /// Nullable columns with a default: SQLAlchemy leaves a `None` out of the `INSERT`, so the
    /// default is stored. Only an update can make them NULL.
    const OMIT_NULL: &'static [&'static str];

    /// How many of the leading columns have no default: the arguments of `new`.
    const REQUIRED: usize;

    /// `new` for code that does not know the type: the values of the first `REQUIRED` columns.
    fn from_required(values: Vec<Value>) -> std::result::Result<Self, usize>;
    /// In the order of `COLUMNS`.
    fn to_values(&self) -> Vec<Value>;
    /// The error is the index of the first value that does not fit.
    fn from_values(values: Vec<Value>) -> std::result::Result<Self, usize>;
}

/// Declares a row struct. `required` fields are the arguments of `new`, in this order;
/// `defaulted` fields get the value SQLAlchemy would give them.
macro_rules! table {
    (
        $(#[$meta:meta])*
        $name:ident = $table:literal,
        key($($key:ident),+),
        on_update($($touched:ident),*),
        secret($($secret:ident),*),
        $(omit_null($($omitted:ident),+),)?
        required { $($req:ident: $req_type:ty => $req_sql:expr,)* }
        defaulted { $($def:ident: $def_type:ty => $def_sql:expr, = $default:expr;)* }
    ) => {
        $(#[$meta])*
        #[derive(Clone, PartialEq)]
        pub struct $name {
            $(pub $req: $req_type,)*
            $(pub $def: $def_type,)*
        }

        impl $name {
            #[allow(clippy::too_many_arguments, clippy::new_without_default)]
            pub fn new($($req: $req_type),*) -> Self {
                Self { $($req,)* $($def: $default,)* }
            }
        }

        impl std::fmt::Debug for $name {
            fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
                const SECRET: &[&str] = &[$(stringify!($secret)),*];
                let mut out = f.debug_struct(stringify!($name));
                $(crate::table::field(&mut out, SECRET, stringify!($req), &self.$req);)*
                $(crate::table::field(&mut out, SECRET, stringify!($def), &self.$def);)*
                out.finish()
            }
        }

        impl crate::table::Table for $name {
            const NAME: &'static str = $table;
            const COLUMNS: &'static [crate::value::Column] = &[
                $(crate::value::Column {
                    name: stringify!($req),
                    sql: $req_sql,
                    nullable: <$req_type as crate::value::Field>::NULLABLE,
                },)*
                $(crate::value::Column {
                    name: stringify!($def),
                    sql: $def_sql,
                    nullable: <$def_type as crate::value::Field>::NULLABLE,
                },)*
            ];
            const PRIMARY_KEY: &'static [&'static str] = &[$(stringify!($key)),+];
            const ON_UPDATE: &'static [&'static str] = &[$(stringify!($touched)),*];

            const OMIT_NULL: &'static [&'static str] = &[$($(stringify!($omitted)),+)?];
            const REQUIRED: usize = [$(stringify!($req)),*].len();

            fn from_required(
                values: Vec<crate::value::Value>,
            ) -> std::result::Result<Self, usize> {
                #[allow(unused_variables, unused_mut)]
                let mut values = values.into_iter().enumerate();
                Ok(Self::new($(crate::table::take::<$req_type>(&mut values)?),*))
            }

            fn to_values(&self) -> Vec<crate::value::Value> {
                vec![
                    $(crate::value::Field::to_value(&self.$req),)*
                    $(crate::value::Field::to_value(&self.$def),)*
                ]
            }

            fn from_values(
                values: Vec<crate::value::Value>,
            ) -> std::result::Result<Self, usize> {
                let mut values = values.into_iter().enumerate();
                Ok(Self {
                    $($req: crate::table::take(&mut values)?,)*
                    $($def: crate::table::take(&mut values)?,)*
                })
            }
        }
    };
}
pub(crate) use table;

pub(crate) fn field(
    out: &mut std::fmt::DebugStruct<'_, '_>,
    secret: &[&str],
    name: &str,
    value: &dyn std::fmt::Debug,
) {
    if secret.contains(&name) {
        out.field(name, &format_args!("<redacted>"));
    } else {
        out.field(name, value);
    }
}

pub(crate) fn take<T: crate::value::Field>(
    values: &mut impl Iterator<Item = (usize, Value)>,
) -> std::result::Result<T, usize> {
    let (index, value) = values.next().ok_or(usize::MAX)?;
    T::from_value(value).ok_or(index)
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Op {
    Eq,
    Ne,
    Lt,
    Le,
    Gt,
    Ge,
}

/// A condition of a `WHERE` clause.
#[derive(Debug, Clone, PartialEq)]
pub enum Cond {
    /// With [`Value::Null`], `Eq` and `Ne` become `IS NULL` and `IS NOT NULL`.
    Compare(&'static str, Op, Value),
    In(&'static str, Vec<Value>),
    Any(Vec<Cond>),
    All(Vec<Cond>),
}

/// Which rows of a table, in which order. All conditions must hold.
#[derive(Debug, Clone)]
pub struct Query<T> {
    conditions: Vec<Cond>,
    order: Vec<(&'static str, bool)>,
    limit: Option<u32>,
    for_update: bool,
    table: PhantomData<T>,
}

impl<T: Table> Default for Query<T> {
    fn default() -> Self {
        Self {
            conditions: Vec::new(),
            order: Vec::new(),
            limit: None,
            for_update: false,
            table: PhantomData,
        }
    }
}

macro_rules! comparisons {
    ($($method:ident => $op:ident,)+) => {
        $(pub fn $method(self, column: &'static str, value: impl Into<Value>) -> Self {
            self.filter(Cond::Compare(column, Op::$op, value.into()))
        })+
    };
}

impl<T: Table> Query<T> {
    pub fn new() -> Self {
        Self::default()
    }

    comparisons! { eq => Eq, ne => Ne, lt => Lt, le => Le, gt => Gt, ge => Ge, }

    pub fn is_null(self, column: &'static str) -> Self {
        self.eq(column, Value::Null)
    }

    pub fn not_null(self, column: &'static str) -> Self {
        self.ne(column, Value::Null)
    }

    pub fn one_of<V: Into<Value>>(
        self,
        column: &'static str,
        values: impl IntoIterator<Item = V>,
    ) -> Self {
        let values = values.into_iter().map(Into::into).collect();
        self.filter(Cond::In(column, values))
    }

    pub fn filter(mut self, condition: Cond) -> Self {
        self.conditions.push(condition);
        self
    }

    pub fn ascending(mut self, column: &'static str) -> Self {
        self.order.push((column, false));
        self
    }

    pub fn descending(mut self, column: &'static str) -> Self {
        self.order.push((column, true));
        self
    }

    pub fn limit(mut self, rows: u32) -> Self {
        self.limit = Some(rows);
        self
    }

    /// Locks the rows until the transaction ends. SQLite has no row locks and ignores it.
    pub fn for_update(mut self) -> Self {
        self.for_update = true;
        self
    }
}

pub(crate) fn column<T: Table>(name: &str) -> Result<Column> {
    T::COLUMNS
        .iter()
        .find(|column| column.name == name)
        .copied()
        .ok_or_else(|| Error::UnknownColumn {
            table: T::NAME,
            column: name.to_owned(),
        })
}

fn render<T: Table>(
    tx: &Tx<'_>,
    condition: &Cond,
    sql: &mut String,
    params: &mut Vec<Value>,
) -> Result<()> {
    match condition {
        Cond::Compare(name, op, value) => {
            column::<T>(name)?;
            let operator = match (op, value) {
                (Op::Eq, Value::Null) => "IS NULL",
                (Op::Ne, Value::Null) => "IS NOT NULL",
                (Op::Eq, _) => "=",
                (Op::Ne, _) => "!=",
                (Op::Lt, _) => "<",
                (Op::Le, _) => "<=",
                (Op::Gt, _) => ">",
                (Op::Ge, _) => ">=",
            };
            sql.push_str(&format!("`{name}` {operator}"));
            if !(matches!(value, Value::Null) && matches!(op, Op::Eq | Op::Ne)) {
                sql.push(' ');
                sql.push_str(tx.mark(value));
                params.push(value.clone());
            }
        }
        Cond::In(name, values) => {
            column::<T>(name)?;
            if values.is_empty() {
                sql.push_str("1 = 0");
                return Ok(());
            }
            let marks: Vec<_> = values.iter().map(|value| tx.mark(value)).collect();
            sql.push_str(&format!("`{name}` IN ({})", marks.join(", ")));
            params.extend(values.iter().cloned());
        }
        Cond::Any(parts) | Cond::All(parts) => {
            let (joiner, empty) = match condition {
                Cond::Any(_) => (" OR ", "1 = 0"),
                _ => (" AND ", "1 = 1"),
            };
            if parts.is_empty() {
                sql.push_str(empty);
                return Ok(());
            }
            sql.push('(');
            for (index, part) in parts.iter().enumerate() {
                if index > 0 {
                    sql.push_str(joiner);
                }
                render::<T>(tx, part, sql, params)?;
            }
            sql.push(')');
        }
    }
    Ok(())
}

fn where_clause<T: Table>(
    tx: &Tx<'_>,
    conditions: &[Cond],
    sql: &mut String,
    params: &mut Vec<Value>,
) -> Result<()> {
    for (index, condition) in conditions.iter().enumerate() {
        sql.push_str(if index == 0 { " WHERE " } else { " AND " });
        render::<T>(tx, condition, sql, params)?;
    }
    Ok(())
}

fn key_conditions<T: Table>(row: &T) -> Vec<Cond> {
    let values = row.to_values();
    T::COLUMNS
        .iter()
        .zip(values)
        .filter(|(column, _)| T::PRIMARY_KEY.contains(&column.name))
        .map(|(column, value)| Cond::Compare(column.name, Op::Eq, value))
        .collect()
}

impl Tx<'_> {
    /// Inserts a row. An `id` of 0 as the only key lets the database assign one. Returns the
    /// `id` of the row, or 0 for a table without one.
    pub async fn insert<T: Table>(&mut self, row: &T) -> Result<i64> {
        let mut names = Vec::new();
        let mut marks = Vec::new();
        let mut params = Vec::new();
        let mut id = 0;
        for (column, value) in T::COLUMNS.iter().zip(row.to_values()) {
            if column.name == "id" && T::PRIMARY_KEY == ["id"] {
                if value == Value::Int(0) {
                    continue;
                }
                if let Value::Int(given) = value {
                    id = given;
                }
            }
            if value == Value::Null && T::OMIT_NULL.contains(&column.name) {
                continue;
            }
            names.push(format!("`{}`", column.name));
            marks.push(self.mark(&value));
            params.push(value);
        }
        let sql = format!(
            "INSERT INTO `{}` ({}) VALUES ({})",
            T::NAME,
            names.join(", "),
            marks.join(", ")
        );
        let done = self.execute(sql, &params).await?;
        let assigns = T::PRIMARY_KEY == ["id"] && id == 0;
        Ok(if assigns { done.last_id } else { id })
    }

    pub async fn select<T: Table>(&mut self, query: Query<T>) -> Result<Vec<T>> {
        let selected: Vec<_> = T::COLUMNS
            .iter()
            .map(|column| self.selected(column.name, column.sql))
            .collect();
        let mut sql = format!("SELECT {} FROM `{}`", selected.join(", "), T::NAME);
        let mut params = Vec::new();
        where_clause::<T>(self, &query.conditions, &mut sql, &mut params)?;
        for (index, (name, descending)) in query.order.iter().enumerate() {
            column::<T>(name)?;
            sql.push_str(if index == 0 { " ORDER BY " } else { ", " });
            // Qualified: a selected `CAST(..)` must not take the place of the column.
            sql.push_str(&format!("`{}`.`{name}`", T::NAME));
            if *descending {
                sql.push_str(" DESC");
            }
        }
        if let Some(limit) = query.limit {
            sql.push_str(&format!(" LIMIT {limit}"));
        }
        if query.for_update && !self.is_sqlite() {
            sql.push_str(" FOR UPDATE");
        }
        let kinds: Vec<_> = T::COLUMNS.iter().map(|c| (c.name, c.sql)).collect();
        let rows = self.fetch(T::NAME, sql, &params, &kinds).await?;
        rows.into_iter()
            .map(|values| {
                T::from_values(values).map_err(|index| Error::Value {
                    table: T::NAME,
                    column: T::COLUMNS.get(index).map_or("?", |column| column.name),
                })
            })
            .collect()
    }

    pub async fn first<T: Table>(&mut self, query: Query<T>) -> Result<Option<T>> {
        Ok(self.select(query.limit(1)).await?.into_iter().next())
    }

    /// The row with this `id`.
    pub async fn get<T: Table>(&mut self, id: i64) -> Result<Option<T>> {
        self.first(Query::new().eq("id", id)).await
    }

    pub async fn count<T: Table>(&mut self, query: Query<T>) -> Result<i64> {
        let mut sql = format!("SELECT COUNT(*) FROM `{}`", T::NAME);
        let mut params = Vec::new();
        where_clause::<T>(self, &query.conditions, &mut sql, &mut params)?;
        let kinds = [("count", crate::value::Sql::Integer)];
        let rows = self.fetch(T::NAME, sql, &params, &kinds).await?;
        match rows.first().and_then(|row| row.first()) {
            Some(Value::Int(count)) => Ok(*count),
            _ => Err(Error::Value {
                table: T::NAME,
                column: "count",
            }),
        }
    }

    /// Writes what differs between the row as read and as changed, like SQLAlchemy's unit of
    /// work: untouched columns keep what others wrote meanwhile. Without a difference nothing
    /// happens. [`Error::Stale`] if the row is gone. Returns whether something was written.
    pub async fn update<T: Table>(&mut self, before: &T, after: &T) -> Result<bool> {
        let changes: Vec<(&'static str, Value)> = T::COLUMNS
            .iter()
            .zip(before.to_values().into_iter().zip(after.to_values()))
            .filter(|(_, (old, new))| old != new)
            .map(|(column, (_, new))| (column.name, new))
            .collect();
        if changes.is_empty() {
            return Ok(false);
        }
        let mut query = Query::<T>::new();
        for condition in key_conditions(before) {
            query = query.filter(condition);
        }
        if self.update_where(query, &changes).await? == 0 {
            return Err(Error::Stale(T::NAME));
        }
        Ok(true)
    }

    /// `UPDATE .. WHERE`, deciding in the database. Returns the number of matched rows.
    pub async fn update_where<T: Table>(
        &mut self,
        query: Query<T>,
        changes: &[(&'static str, Value)],
    ) -> Result<u64> {
        let mut changes = changes.to_vec();
        for name in T::ON_UPDATE {
            if !changes.iter().any(|(changed, _)| changed == name) {
                changes.push((name, Value::DateTime(utcnow())));
            }
        }
        let mut assignments = Vec::new();
        let mut params = Vec::new();
        for (name, value) in changes {
            column::<T>(name)?;
            assignments.push(format!("`{name}` = {}", self.mark(&value)));
            params.push(value);
        }
        if assignments.is_empty() {
            return Ok(0);
        }
        let mut sql = format!("UPDATE `{}` SET {}", T::NAME, assignments.join(", "));
        where_clause::<T>(self, &query.conditions, &mut sql, &mut params)?;
        Ok(self.execute(sql, &params).await?.rows)
    }

    /// Cascades are the database's. Returns whether the row was still there.
    pub async fn delete<T: Table>(&mut self, row: &T) -> Result<bool> {
        let mut query = Query::<T>::new();
        for condition in key_conditions(row) {
            query = query.filter(condition);
        }
        Ok(self.delete_where(query).await? > 0)
    }

    pub async fn delete_where<T: Table>(&mut self, query: Query<T>) -> Result<u64> {
        let mut sql = format!("DELETE FROM `{}`", T::NAME);
        let mut params = Vec::new();
        where_clause::<T>(self, &query.conditions, &mut sql, &mut params)?;
        Ok(self.execute(sql, &params).await?.rows)
    }
}
