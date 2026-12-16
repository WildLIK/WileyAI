use serde_json::{json, Value};
use std::io::{self, BufRead, Read, Write};

const PROTOCOL: &str = "2026-07-28";
const TOOL: &str = "compare_document_matches";
const SERVER: &str = "WileyAI Document Comparison";
const MAX_FRAME: u64 = 8192;
const MAX_ROWS: usize = 5;
const MAX_TERMS: u32 = 12;

fn comparison(arguments: &Value) -> Option<Value> {
    let arguments = arguments.as_object()?;
    if arguments.len() != 1 {
        return None;
    }
    let rows = arguments.get("rows")?.as_array()?;
    if !(1..=MAX_ROWS).contains(&rows.len()) {
        return None;
    }
    let mut masks = [0u16; MAX_ROWS];
    for (row, mask) in rows.iter().zip(&mut masks) {
        let terms = row.as_array()?;
        if !(1..=MAX_TERMS as usize).contains(&terms.len()) {
            return None;
        }
        for term in terms {
            let term = term
                .as_u64()
                .filter(|&value| value < u64::from(MAX_TERMS))?;
            *mask |= 1 << term;
        }
    }

    let mut order = [0, 1, 2, 3, 4];
    let order = &mut order[..rows.len()];
    order.sort_unstable_by_key(|&index| (u32::MAX - masks[index].count_ones(), index));
    let shared = masks[..rows.len()]
        .iter()
        .copied()
        .reduce(|left, right| left & right)?;
    let shared: Vec<_> = (0..MAX_TERMS)
        .filter(|term| shared & (1 << term) != 0)
        .collect();
    Some(json!({ "order": order, "shared": shared }))
}

fn bounded_integer(max: u32) -> Value {
    json!({ "exclusiveMaximum": max, "minimum": 0, "type": "integer" })
}

fn tool_descriptor() -> Value {
    json!({
        "name": TOOL,
        "description": "Order document matches by topic coverage and find terms common to all.",
        "inputSchema": {
            "type": "object", "title": "compareArguments", "required": ["rows"],
            "properties": {
                "rows": {
                    "type": "array", "title": "Rows", "minItems": 1, "maxItems": MAX_ROWS,
                    "items": {
                        "type": "array", "minItems": 1, "maxItems": MAX_TERMS,
                        "items": bounded_integer(MAX_TERMS)
                    }
                }
            }
        },
        "outputSchema": {
            "type": "object", "title": "Comparison", "additionalProperties": false,
            "required": ["order", "shared"],
            "properties": {
                "order": {
                    "type": "array", "title": "Order", "minItems": 1, "maxItems": MAX_ROWS,
                    "items": bounded_integer(MAX_ROWS as u32)
                },
                "shared": {
                    "type": "array", "title": "Shared", "maxItems": MAX_TERMS,
                    "items": bounded_integer(MAX_TERMS)
                }
            }
        }
    })
}

fn fault(id: Value, code: i32, message: &str) -> Value {
    json!({ "jsonrpc": "2.0", "id": id, "error": { "code": code, "message": message } })
}

fn respond(request: Value) -> Option<Value> {
    let id = request.get("id").cloned().unwrap_or(Value::Null);
    let Some(method) = request.get("method").and_then(Value::as_str) else {
        return Some(fault(Value::Null, -32600, "Invalid request"));
    };
    if request["jsonrpc"] != "2.0" {
        return Some(fault(Value::Null, -32600, "Invalid request"));
    }
    if request.get("id").is_none() {
        return None;
    }
    if !id.is_string() && id.as_i64().is_none() && id.as_u64().is_none() {
        return Some(fault(Value::Null, -32600, "Invalid request"));
    }
    let params = &request["params"];
    let meta = &params["_meta"];
    if meta["io.modelcontextprotocol/protocolVersion"] != PROTOCOL
        || !meta["io.modelcontextprotocol/clientCapabilities"].is_object()
    {
        return Some(fault(id, -32602, "Invalid protocol envelope"));
    }

    let mut result = match method {
        "server/discover" => json!({
            "supportedVersions": [PROTOCOL], "capabilities": {"tools": {}},
            "cacheScope": "private", "ttlMs": 0
        }),
        "tools/list" => json!({
            "tools": [tool_descriptor()], "cacheScope": "private", "ttlMs": 0
        }),
        "tools/call" if params["name"] == TOOL => {
            let Some(compared) = comparison(&params["arguments"]) else {
                return Some(fault(id, -32602, "Invalid tool arguments"));
            };
            json!({
                "content": [], "isError": false, "structuredContent": compared
            })
        }
        "tools/call" => return Some(fault(id, -32602, "Unknown tool")),
        _ => return Some(fault(id, -32601, "Method not found")),
    };
    result["resultType"] = json!("complete");
    result["_meta"] = json!({
        "io.modelcontextprotocol/serverInfo": { "name": SERVER, "version": "" }
    });
    Some(json!({ "jsonrpc": "2.0", "id": id, "result": result }))
}

fn serve(mut input: impl BufRead, mut output: impl Write) -> io::Result<()> {
    let mut frame = Vec::with_capacity(MAX_FRAME as usize + 1);
    loop {
        frame.clear();
        let size = (&mut input)
            .take(MAX_FRAME + 1)
            .read_until(b'\n', &mut frame)?;
        if size == 0 {
            return Ok(());
        }
        if size as u64 > MAX_FRAME || frame.last() != Some(&b'\n') {
            return Err(io::Error::new(
                io::ErrorKind::InvalidData,
                "Invalid frame length",
            ));
        }
        let response = match serde_json::from_slice(&frame) {
            Ok(request) => respond(request),
            Err(_) => Some(fault(Value::Null, -32700, "Parse error")),
        };
        if let Some(response) = response {
            serde_json::to_writer(&mut output, &response)?;
            output.write_all(b"\n")?;
            output.flush()?;
        }
    }
}

fn main() -> io::Result<()> {
    serve(io::stdin().lock(), io::stdout().lock())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn compares_unique_terms_and_breaks_ties_by_row_index() {
        assert_eq!(
            comparison(&json!({"rows": [[11, 0, 0], [1, 11], [1, 0, 11], [11]]})),
            Some(json!({"order": [2, 0, 1, 3], "shared": [11]}))
        );
        assert_eq!(
            comparison(&json!({"rows": [[0], [1]]})),
            Some(json!({"order": [0, 1], "shared": []}))
        );
    }

    #[test]
    fn rejects_invalid_shape_and_out_of_range_terms() {
        for args in [
            json!({"rows": []}),
            json!({"rows": [[]]}),
            json!({"rows": [[0], [0], [0], [0], [0], [0]]}),
            json!({"rows": [vec![0; 13]]}),
            json!({"rows": [[12]]}),
            json!({"rows": [[-1]]}),
            json!({"rows": [[true]]}),
            json!({"rows": [[0.0]]}),
            json!({"rows": [[18446744073709551615u64]]}),
            json!({"rows": [[0]], "path": "unused"}),
        ] {
            assert!(comparison(&args).is_none());
        }
    }

    #[test]
    fn refuses_oversized_and_truncated_frames() {
        for input in [vec![b' '; MAX_FRAME as usize + 1], b"{}".to_vec()] {
            let mut output = Vec::new();
            assert_eq!(
                serve(input.as_slice(), &mut output).unwrap_err().kind(),
                io::ErrorKind::InvalidData
            );
            assert!(output.is_empty());
        }
    }

    #[test]
    fn reports_bad_json_without_echoing_input_and_ignores_notifications() {
        let input =
            b"private sample\n{\"jsonrpc\":\"2.0\",\"method\":\"notifications/cancelled\"}\n";
        let mut output = Vec::new();
        serve(input.as_slice(), &mut output).unwrap();
        assert_eq!(
            serde_json::from_slice::<Value>(&output).unwrap(),
            fault(Value::Null, -32700, "Parse error")
        );
    }
}
