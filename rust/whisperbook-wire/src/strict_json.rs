use crate::error::{Result, WireError};
use serde::de::DeserializeOwned;
use serde_json::{Map, Number, Value};

/// Maximum JSON nesting depth accepted by the strict parser.
pub const MAX_JSON_DEPTH: usize = 128;

/// Maximum exact IEEE-754 integer (`2^53 - 1`).
pub const MAX_SAFE_INTEGER: i64 = 9_007_199_254_740_991;
/// Minimum exact IEEE-754 integer (`-(2^53 - 1)`).
pub const MIN_SAFE_INTEGER: i64 = -9_007_199_254_740_991;

/// Parse JSON text strictly per Contracts v2.0 interoperability rules:
/// - rejects duplicate object keys at every nesting level
/// - rejects non-finite numbers (`NaN`, `Infinity`)
/// - rejects integers outside IEEE-754 safe range `±(2^53 - 1)`
/// - rejects unpaired UTF-16 surrogates
/// - rejects nesting deeper than [`MAX_JSON_DEPTH`]
/// - rejects trailing non-whitespace bytes
pub fn parse_strict_value(input: &str) -> Result<Value> {
    let mut parser = StrictParser::new(input.as_bytes());
    let value = parser.parse_value(0)?;
    parser.skip_ws();
    if parser.pos != parser.bytes.len() {
        return Err(WireError::invalid_input(format!(
            "trailing characters at byte offset {}",
            parser.pos
        )));
    }
    Ok(value)
}

/// Deserialize a typed DTO strictly from JSON text.
pub fn from_str_strict<T: DeserializeOwned>(input: &str) -> Result<T> {
    let value = parse_strict_value(input)?;
    serde_json::from_value(value).map_err(|e| WireError::invalid_input(e.to_string()))
}

/// Deserialize a typed DTO strictly from UTF-8 JSON bytes.
pub fn from_slice_strict<T: DeserializeOwned>(bytes: &[u8]) -> Result<T> {
    let text = std::str::from_utf8(bytes)
        .map_err(|e| WireError::invalid_input(format!("invalid UTF-8 JSON: {e}")))?;
    from_str_strict(text)
}

struct StrictParser<'a> {
    bytes: &'a [u8],
    pos: usize,
}

impl<'a> StrictParser<'a> {
    fn new(bytes: &'a [u8]) -> Self {
        Self { bytes, pos: 0 }
    }

    fn peek(&self) -> Option<u8> {
        self.bytes.get(self.pos).copied()
    }

    fn bump(&mut self) -> Option<u8> {
        let b = self.peek()?;
        self.pos += 1;
        Some(b)
    }

    fn skip_ws(&mut self) {
        while let Some(b) = self.peek() {
            if matches!(b, b' ' | b'\t' | b'\r' | b'\n') {
                self.pos += 1;
            } else {
                break;
            }
        }
    }

    fn parse_value(&mut self, depth: usize) -> Result<Value> {
        if depth > MAX_JSON_DEPTH {
            return Err(WireError::resource_exhausted("JSON nesting depth exceeded"));
        }
        self.skip_ws();
        match self.peek() {
            Some(b'{') => self.parse_object(depth + 1),
            Some(b'[') => self.parse_array(depth + 1),
            Some(b'"') => self.parse_string().map(Value::String),
            Some(b't') => self.expect_literal(b"true", Value::Bool(true)),
            Some(b'f') => self.expect_literal(b"false", Value::Bool(false)),
            Some(b'n') => self.expect_literal(b"null", Value::Null),
            Some(b'-' | b'0'..=b'9') => self.parse_number(),
            Some(other) => Err(WireError::invalid_input(format!(
                "unexpected byte 0x{other:02x} at offset {}",
                self.pos
            ))),
            None => Err(WireError::invalid_input("unexpected end of JSON input")),
        }
    }

    fn expect_literal(&mut self, lit: &[u8], out: Value) -> Result<Value> {
        if self.bytes[self.pos..].starts_with(lit) {
            self.pos += lit.len();
            Ok(out)
        } else {
            Err(WireError::invalid_input(format!(
                "invalid JSON literal at offset {}",
                self.pos
            )))
        }
    }

    fn parse_object(&mut self, depth: usize) -> Result<Value> {
        self.bump(); // '{'
        let mut map = Map::new();
        self.skip_ws();
        if self.peek() == Some(b'}') {
            self.bump();
            return Ok(Value::Object(map));
        }
        loop {
            self.skip_ws();
            if self.peek() != Some(b'"') {
                return Err(WireError::invalid_input(format!(
                    "expected object key string at offset {}",
                    self.pos
                )));
            }
            let key = self.parse_string()?;
            if map.contains_key(&key) {
                return Err(WireError::invalid_input(format!(
                    "duplicate JSON object key: {key:?}"
                )));
            }
            self.skip_ws();
            if self.bump() != Some(b':') {
                return Err(WireError::invalid_input(format!(
                    "expected ':' after key at offset {}",
                    self.pos
                )));
            }
            let val = self.parse_value(depth)?;
            map.insert(key, val);
            self.skip_ws();
            match self.bump() {
                Some(b',') => continue,
                Some(b'}') => return Ok(Value::Object(map)),
                _ => {
                    return Err(WireError::invalid_input(format!(
                        "expected ',' or '}}' in object at offset {}",
                        self.pos
                    )));
                }
            }
        }
    }

    fn parse_array(&mut self, depth: usize) -> Result<Value> {
        self.bump(); // '['
        let mut items = Vec::new();
        self.skip_ws();
        if self.peek() == Some(b']') {
            self.bump();
            return Ok(Value::Array(items));
        }
        loop {
            items.push(self.parse_value(depth)?);
            self.skip_ws();
            match self.bump() {
                Some(b',') => continue,
                Some(b']') => return Ok(Value::Array(items)),
                _ => {
                    return Err(WireError::invalid_input(format!(
                        "expected ',' or ']' in array at offset {}",
                        self.pos
                    )));
                }
            }
        }
    }

    fn parse_string(&mut self) -> Result<String> {
        self.bump(); // opening '"'
        let mut out = String::new();
        while let Some(b) = self.peek() {
            match b {
                b'"' => {
                    self.bump();
                    return Ok(out);
                }
                b'\\' => {
                    self.bump();
                    let esc = self
                        .bump()
                        .ok_or_else(|| WireError::invalid_input("unterminated string escape"))?;
                    match esc {
                        b'"' => out.push('"'),
                        b'\\' => out.push('\\'),
                        b'/' => out.push('/'),
                        b'b' => out.push('\u{0008}'),
                        b'f' => out.push('\u{000C}'),
                        b'n' => out.push('\n'),
                        b'r' => out.push('\r'),
                        b't' => out.push('\t'),
                        b'u' => {
                            let code = self.parse_hex4()?;
                            if (0xD800..=0xDBFF).contains(&code) {
                                // High surrogate: must be followed immediately by \uXXXX low surrogate.
                                if !self.bytes[self.pos..].starts_with(b"\\u") {
                                    return Err(WireError::invalid_input(
                                        "lone high UTF-16 surrogate in JSON string",
                                    ));
                                }
                                self.pos += 2;
                                let low = self.parse_hex4()?;
                                if !(0xDC00..=0xDFFF).contains(&low) {
                                    return Err(WireError::invalid_input(
                                        "invalid low UTF-16 surrogate in JSON string",
                                    ));
                                }
                                let scalar = 0x10000
                                    + (((u32::from(code) - 0xD800) << 10)
                                        | (u32::from(low) - 0xDC00));
                                let ch = char::from_u32(scalar).ok_or_else(|| {
                                    WireError::invalid_input("invalid Unicode scalar")
                                })?;
                                out.push(ch);
                            } else if (0xDC00..=0xDFFF).contains(&code) {
                                return Err(WireError::invalid_input(
                                    "lone low UTF-16 surrogate in JSON string",
                                ));
                            } else {
                                let ch = char::from_u32(u32::from(code)).ok_or_else(|| {
                                    WireError::invalid_input("invalid Unicode scalar")
                                })?;
                                out.push(ch);
                            }
                        }
                        other => {
                            return Err(WireError::invalid_input(format!(
                                "invalid string escape \\{}",
                                other as char
                            )));
                        }
                    }
                }
                0x00..=0x1F => {
                    return Err(WireError::invalid_input(
                        "unescaped control character in JSON string",
                    ));
                }
                _ => {
                    // Advance over a complete valid UTF-8 scalar run until '"' or '\\' or control char.
                    let start = self.pos;
                    while let Some(&c) = self.bytes.get(self.pos) {
                        if c == b'"' || c == b'\\' || c < 0x20 {
                            break;
                        }
                        self.pos += 1;
                    }
                    let slice = std::str::from_utf8(&self.bytes[start..self.pos])
                        .map_err(|_| WireError::invalid_input("invalid UTF-8 in JSON string"))?;
                    out.push_str(slice);
                }
            }
        }
        Err(WireError::invalid_input("unterminated JSON string"))
    }

    fn parse_hex4(&mut self) -> Result<u16> {
        if self.pos + 4 > self.bytes.len() {
            return Err(WireError::invalid_input("truncated \\uXXXX escape"));
        }
        let hex = std::str::from_utf8(&self.bytes[self.pos..self.pos + 4])
            .map_err(|_| WireError::invalid_input("invalid \\uXXXX escape"))?;
        self.pos += 4;
        u16::from_str_radix(hex, 16)
            .map_err(|_| WireError::invalid_input("non-hex digit in \\uXXXX escape"))
    }

    fn parse_number(&mut self) -> Result<Value> {
        let start = self.pos;
        if self.peek() == Some(b'-') {
            self.bump();
        }
        match self.peek() {
            Some(b'0') => {
                self.bump();
            }
            Some(b'1'..=b'9') => {
                while matches!(self.peek(), Some(b'0'..=b'9')) {
                    self.bump();
                }
            }
            _ => {
                return Err(WireError::invalid_input(format!(
                    "invalid number at offset {start}"
                )));
            }
        }

        let mut is_float = false;
        if self.peek() == Some(b'.') {
            is_float = true;
            self.bump();
            if !matches!(self.peek(), Some(b'0'..=b'9')) {
                return Err(WireError::invalid_input(format!(
                    "expected fractional digit at offset {}",
                    self.pos
                )));
            }
            while matches!(self.peek(), Some(b'0'..=b'9')) {
                self.bump();
            }
        }

        if matches!(self.peek(), Some(b'e' | b'E')) {
            is_float = true;
            self.bump();
            if matches!(self.peek(), Some(b'+' | b'-')) {
                self.bump();
            }
            if !matches!(self.peek(), Some(b'0'..=b'9')) {
                return Err(WireError::invalid_input(format!(
                    "expected exponent digit at offset {}",
                    self.pos
                )));
            }
            while matches!(self.peek(), Some(b'0'..=b'9')) {
                self.bump();
            }
        }

        let raw = std::str::from_utf8(&self.bytes[start..self.pos])
            .map_err(|_| WireError::invalid_input("invalid UTF-8 in number"))?;

        if !is_float {
            let parsed = raw.parse::<i64>().map_err(|_| {
                WireError::invalid_input(format!("integer outside interoperable safe range: {raw}"))
            })?;
            if !(MIN_SAFE_INTEGER..=MAX_SAFE_INTEGER).contains(&parsed) {
                return Err(WireError::invalid_input(format!(
                    "integer outside IEEE-754 safe range: {raw}"
                )));
            }
            if parsed >= 0 && !raw.starts_with('-') {
                return Ok(Value::Number(Number::from(parsed as u64)));
            }
            return Ok(Value::Number(Number::from(parsed)));
        }

        let f = raw
            .parse::<f64>()
            .map_err(|_| WireError::invalid_input(format!("invalid float number: {raw}")))?;
        if !f.is_finite() {
            return Err(WireError::invalid_input(format!(
                "non-finite JSON number: {raw}"
            )));
        }
        let num = Number::from_f64(f)
            .ok_or_else(|| WireError::invalid_input(format!("non-representable float: {raw}")))?;
        Ok(Value::Number(num))
    }
}
