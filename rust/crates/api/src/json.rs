//! Request bodies read the way Python's `json.loads` reads them, with its error texts and
//! positions, because a 422 names both.

use thermoctl_devices::pyjson::Json;

/// Deeper bodies are refused; Python gives up at a depth that depends on its stack.
const MAX_DEPTH: usize = 1000;
/// `int()` refuses longer literals.
const MAX_INT_DIGITS: usize = 4300;

#[derive(Debug, Clone, PartialEq)]
pub enum Value {
    Null,
    Bool(bool),
    /// The literal: Python's integers have no bound.
    Int(String),
    Float(f64),
    Str(String),
    /// A string with a lone surrogate, which Python can hold but never send back.
    Surrogate(String),
    List(Vec<Value>),
    Object(Vec<(String, Value)>),
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Failure {
    /// `JSONDecodeError`: message and character position.
    Invalid(&'static str, usize),
    /// Anything else Python's parser raises: "There was an error parsing the body".
    Unreadable,
}

impl Value {
    pub fn get(&self, name: &str) -> Option<&Value> {
        match self {
            Value::Object(fields) => fields
                .iter()
                .find(|(key, _)| key == name)
                .map(|(_, value)| value),
            _ => None,
        }
    }

    /// The input as an error echoes it. `None` where Python cannot write it.
    pub fn echo(&self) -> Option<String> {
        let list = |items: Option<Vec<String>>| items.map(|items| items.join(","));
        Some(match self {
            Value::Null => "null".to_owned(),
            Value::Bool(value) => value.to_string(),
            Value::Int(literal) => literal.clone(),
            Value::Float(value) if value.is_finite() => Json::Float(*value).compact(),
            Value::Float(_) | Value::Surrogate(_) => return None,
            Value::Str(text) => Json::text(text.clone()).compact(),
            Value::List(items) => {
                format!("[{}]", list(items.iter().map(Value::echo).collect())?)
            }
            Value::Object(fields) => {
                let entries = fields
                    .iter()
                    .map(|(key, value)| {
                        let key = Json::text(key.clone()).compact();
                        Some(format!("{key}:{}", value.echo()?))
                    })
                    .collect();
                format!("{{{}}}", list(entries)?)
            }
        })
    }
}

pub fn parse(body: &[u8]) -> Result<Value, Failure> {
    let body = body.strip_prefix(b"\xef\xbb\xbf").unwrap_or(body);
    let text = std::str::from_utf8(body).map_err(|_| Failure::Unreadable)?;
    let mut parser = Parser {
        chars: text.chars().collect(),
        at: 0,
    };
    parser.space();
    let value = parser.value(0)?;
    parser.space();
    if parser.at != parser.chars.len() {
        return Err(Failure::Invalid("Extra data", parser.at));
    }
    Ok(value)
}

struct Parser {
    chars: Vec<char>,
    at: usize,
}

impl Parser {
    fn peek(&self) -> Option<char> {
        self.chars.get(self.at).copied()
    }

    fn space(&mut self) {
        while matches!(self.peek(), Some(' ' | '\t' | '\n' | '\r')) {
            self.at += 1;
        }
    }

    fn literal(&mut self, word: &str) -> bool {
        let found = word
            .chars()
            .enumerate()
            .all(|(index, c)| self.chars.get(self.at + index) == Some(&c));
        if found {
            self.at += word.len();
        }
        found
    }

    fn value(&mut self, depth: usize) -> Result<Value, Failure> {
        if depth > MAX_DEPTH {
            return Err(Failure::Unreadable);
        }
        let start = self.at;
        match self.peek() {
            Some('"') => self.string().map(|(text, lone)| {
                if lone {
                    Value::Surrogate(text)
                } else {
                    Value::Str(text)
                }
            }),
            Some('{') => self.object(depth),
            Some('[') => self.array(depth),
            _ if self.literal("null") => Ok(Value::Null),
            _ if self.literal("true") => Ok(Value::Bool(true)),
            _ if self.literal("false") => Ok(Value::Bool(false)),
            _ if self.literal("NaN") => Ok(Value::Float(f64::NAN)),
            _ if self.literal("Infinity") => Ok(Value::Float(f64::INFINITY)),
            _ if self.literal("-Infinity") => Ok(Value::Float(f64::NEG_INFINITY)),
            _ => self
                .number()?
                .ok_or(Failure::Invalid("Expecting value", start)),
        }
    }

    fn digits(&mut self) -> usize {
        let start = self.at;
        while self.peek().is_some_and(|c| c.is_ascii_digit()) {
            self.at += 1;
        }
        self.at - start
    }

    fn number(&mut self) -> Result<Option<Value>, Failure> {
        let start = self.at;
        if self.peek() == Some('-') {
            self.at += 1;
        }
        match self.peek() {
            Some('0') => self.at += 1,
            Some('1'..='9') => {
                self.digits();
            }
            _ => {
                self.at = start;
                return Ok(None);
            }
        }
        let integer_end = self.at;
        let mut float = false;
        if self.peek() == Some('.') {
            self.at += 1;
            if self.digits() == 0 {
                self.at = integer_end;
            } else {
                float = true;
            }
        }
        if matches!(self.peek(), Some('e' | 'E')) {
            let before = self.at;
            self.at += 1;
            if matches!(self.peek(), Some('+' | '-')) {
                self.at += 1;
            }
            if self.digits() == 0 {
                self.at = before;
            } else {
                float = true;
            }
        }
        let text: String = self.chars[start..self.at].iter().collect();
        if float {
            let value = text.parse().map_err(|_| Failure::Unreadable)?;
            return Ok(Some(Value::Float(value)));
        }
        if text.trim_start_matches('-').len() > MAX_INT_DIGITS {
            return Err(Failure::Unreadable);
        }
        // `-0` is the integer 0.
        let text = if text == "-0" { "0".to_owned() } else { text };
        Ok(Some(Value::Int(text)))
    }

    fn hex(&self, at: usize) -> Option<u32> {
        let digits = self.chars.get(at..at + 4)?;
        digits
            .iter()
            .try_fold(0, |value, c| Some(value * 16 + c.to_digit(16)?))
    }

    /// The text and whether it holds a lone surrogate.
    fn string(&mut self) -> Result<(String, bool), Failure> {
        let quote = self.at;
        self.at += 1;
        let mut text = String::new();
        let mut lone = false;
        loop {
            let unterminated = Failure::Invalid("Unterminated string starting at", quote);
            let c = self.peek().ok_or(unterminated)?;
            self.at += 1;
            match c {
                '"' => return Ok((text, lone)),
                '\\' => {
                    let backslash = self.at - 1;
                    let escape = self.peek().ok_or(unterminated)?;
                    self.at += 1;
                    match escape {
                        '"' | '\\' | '/' => text.push(escape),
                        'b' => text.push('\u{8}'),
                        'f' => text.push('\u{c}'),
                        'n' => text.push('\n'),
                        'r' => text.push('\r'),
                        't' => text.push('\t'),
                        'u' => {
                            let bad = Failure::Invalid(
                                "Invalid \\uXXXX escape",
                                self.at.saturating_sub(1),
                            );
                            let mut code = self.hex(self.at).ok_or(bad)?;
                            self.at += 4;
                            if (0xd800..0xdc00).contains(&code)
                                && self.chars.get(self.at) == Some(&'\\')
                                && self.chars.get(self.at + 1) == Some(&'u')
                                && let Some(low) = self.hex(self.at + 2)
                                && (0xdc00..0xe000).contains(&low)
                            {
                                code = 0x10000 + ((code - 0xd800) << 10) + (low - 0xdc00);
                                self.at += 6;
                            }
                            match char::from_u32(code) {
                                Some(c) => text.push(c),
                                None => {
                                    lone = true;
                                    text.push('\u{fffd}');
                                }
                            }
                        }
                        _ => return Err(Failure::Invalid("Invalid \\escape", backslash)),
                    }
                }
                c if c < ' ' => {
                    return Err(Failure::Invalid(
                        "Invalid control character at",
                        self.at - 1,
                    ));
                }
                c => text.push(c),
            }
        }
    }

    fn array(&mut self, depth: usize) -> Result<Value, Failure> {
        self.at += 1;
        self.space();
        let mut items = Vec::new();
        if self.peek() == Some(']') {
            self.at += 1;
            return Ok(Value::List(items));
        }
        loop {
            items.push(self.value(depth + 1)?);
            self.space();
            match self.peek() {
                Some(']') => {
                    self.at += 1;
                    return Ok(Value::List(items));
                }
                Some(',') => {
                    let comma = self.at;
                    self.at += 1;
                    self.space();
                    if self.peek() == Some(']') {
                        return Err(Failure::Invalid(
                            "Illegal trailing comma before end of array",
                            comma,
                        ));
                    }
                }
                _ => return Err(Failure::Invalid("Expecting ',' delimiter", self.at)),
            }
        }
    }

    fn object(&mut self, depth: usize) -> Result<Value, Failure> {
        const NAME: &str = "Expecting property name enclosed in double quotes";
        self.at += 1;
        self.space();
        let mut fields: Vec<(String, Value)> = Vec::new();
        // A repeated name keeps its first place and takes the last value, as a dict does.
        let mut places = std::collections::HashMap::new();
        if self.peek() == Some('}') {
            self.at += 1;
            return Ok(Value::Object(fields));
        }
        loop {
            if self.peek() != Some('"') {
                return Err(Failure::Invalid(NAME, self.at));
            }
            let (name, lone) = self.string()?;
            if lone {
                return Err(Failure::Unreadable);
            }
            self.space();
            if self.peek() != Some(':') {
                return Err(Failure::Invalid("Expecting ':' delimiter", self.at));
            }
            self.at += 1;
            self.space();
            let value = self.value(depth + 1)?;
            match places.get(&name) {
                Some(&place) => {
                    if let Some(field) = fields.get_mut::<usize>(place) {
                        field.1 = value;
                    }
                }
                None => {
                    places.insert(name.clone(), fields.len());
                    fields.push((name, value));
                }
            }
            self.space();
            match self.peek() {
                Some('}') => {
                    self.at += 1;
                    return Ok(Value::Object(fields));
                }
                Some(',') => {
                    let comma = self.at;
                    self.at += 1;
                    self.space();
                    if self.peek() == Some('}') {
                        return Err(Failure::Invalid(
                            "Illegal trailing comma before end of object",
                            comma,
                        ));
                    }
                }
                _ => return Err(Failure::Invalid("Expecting ',' delimiter", self.at)),
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn errors_carry_pythons_text_and_position() {
        for (body, message, at) in [
            (
                "{\"a\":1,}",
                "Illegal trailing comma before end of object",
                6,
            ),
            ("[1,]", "Illegal trailing comma before end of array", 2),
            (
                "{bad",
                "Expecting property name enclosed in double quotes",
                1,
            ),
            ("\"a\\x\"", "Invalid \\escape", 2),
            ("\"\\u12g4\"", "Invalid \\uXXXX escape", 2),
            ("\"abc", "Unterminated string starting at", 0),
            ("1.", "Extra data", 1),
            ("  ", "Expecting value", 2),
        ] {
            assert_eq!(
                parse(body.as_bytes()),
                Err(Failure::Invalid(message, at)),
                "{body}"
            );
        }
        assert_eq!(parse(b"\"\xff\""), Err(Failure::Unreadable));
        assert_eq!(
            parse("[".repeat(100_000).as_bytes()),
            Err(Failure::Unreadable)
        );
    }
}
