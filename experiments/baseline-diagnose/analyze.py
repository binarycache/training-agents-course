"""Sort every attempt of the diagnostic evaluation by its main cause of failure.

Usage: python3 -I analyze.py diagnose_records.jsonl out_dir
Reads only the records (no model). Writes summary.json and examples.json to out_dir.

Each failed attempt gets ONE main cause, the first that applies in this order
(earlier causes make later ones impossible to observe):
  1 answered without running code
  2 its code never parsed: every run hit the "\n written literally" escaping error
  3 its code never parsed: other syntax errors
  4 code ran, but the function was never defined under the name the tests call
  5 hidden tests call it with other arguments (TypeError on arguments)
  6 hidden tests crash inside its function (an exception other than AssertionError)
  7 wrong answer: its function returns wrong values (AssertionError)
plus "ran out of turns" as a flag. Flags describe the whole attempt (an attempt can have several).
"""
import json, re, sys, os, collections, builtins
BUILTINS = set(dir(builtins))

ESC = "unexpected character after line continuation character"
PARSE = "Code parsing failed"

def fn_name(test):
    names = re.findall(r"([A-Za-z_]\w*)\s*\(", test.split("==")[0])
    skip = {"assert", "set", "sorted", "round", "abs", "list", "tuple", "str", "int", "float", "len", "sum", "isclose", "not", "dict", "frozenset", "bool"}
    names = [n for n in names if n not in skip and n != "math"]
    return names[0] if names else None

def runs(rec):
    """(code, output, exit_code) for each tool call, in order."""
    out, trs = [], rec.get("tool_results", [])
    calls = [c for m in rec.get("messages", []) if m.get("role") == "assistant" for c in (m.get("tool_calls") or [])]
    for i, c in enumerate(calls):
        a = c.get("function", {}).get("arguments", "")
        try:
            code = json.loads(a)["code"]
        except Exception:
            code = None
        t = trs[i] if i < len(trs) else {}
        out.append((code, t.get("output", ""), t.get("exit_code")))
    return out

def last_err(text):
    lines = [l for l in (text or "").splitlines() if l.strip()]
    for l in reversed(lines):
        m = re.search(r"(\w+(?:Error|Exception))\b:?\s*(.*)", l)
        if m and m.group(1) != "InterpreterError":
            return m.group(1), m.group(2)[:200]
        if "InterpreterError" in l:
            m2 = re.search(r"due to: (\w+Error): (.*)", l)
            if m2:
                return m2.group(1), m2.group(2)[:200]
            return "InterpreterError", l.split("InterpreterError:", 1)[-1].strip()[:200]
    return None, None

def is_err(o):
    return "Error" in (o or "") or "Traceback" in (o or "")

def classify(rec):
    if rec.get("infra_error"):
        return "harness error (not the model)", [], {}
    fn = fn_name(rec["test_list"][0])
    rs = runs(rec)
    fr = rec.get("finish_reasons", [])
    flags = []
    parsed = [(c, o, e) for c, o, e in rs if c is not None and PARSE not in (o or "")]
    defined = fn and any(re.search(r"def\s+" + re.escape(fn) + r"\s*\(", c) for c, _, _ in parsed)
    other = sorted({n for c, _, _ in parsed for n in re.findall(r"^def\s+([A-Za-z_]\w*)\s*\(", c, re.M)} - {fn})
    n_esc = sum(ESC in (o or "") for _, o, _ in rs)
    if n_esc: flags.append("hit the \\n escaping error")
    if any(PARSE in (o or "") and ESC not in o for _, o, _ in rs): flags.append("other syntax error")
    if any("Forbidden" in (o or "") or "not allowed" in (o or "") for _, o, _ in rs): flags.append("sandbox blocked an import or function")
    if any(re.search(r"The variable .\w+. is not defined", o or "") for _, o, _ in rs): flags.append("used a name it had not defined")
    if "length" in fr: flags.append("reply cut at max tokens")
    last_msg = next((m for m in reversed(rec.get("messages", [])) if m.get("role") == "assistant"), {})
    ran_out = bool(last_msg.get("tool_calls"))
    if ran_out: flags.append("ran out of turns while still running code")
    if rs and is_err(rs[-1][1]) and not ran_out: flags.append("gave a final answer right after an error")
    if not any(fn and (fn + "(") in (c or "") and "assert" in (c or "") for c, o, _ in parsed): flags.append("never ran the example test")
    if any(is_err(o) for _, o, _ in rs): flags.append("hit a tool error")
    failing = [t for t in rec["tests"] if t["exit_code"] != 0]
    et, em = last_err(failing[0]["stderr"] + "\n" + failing[0]["stdout"]) if failing else (None, None)
    info = {"fn": fn, "other_defs": other, "turns": len(fr), "code_runs": len(rs), "escaping_errors": n_esc,
            "failing_test": failing[0]["test"] if failing else None, "hidden_error": (et + ": " + em) if et else None}
    if rec["score"] == 1.0:
        return "passed", flags, info
    if not rs:
        final = (last_msg.get("content") or "")
        if "<tool_call>" in final or '"run_python"' in final:
            return "broken tool call: JSON the server could not parse, so nothing ran", flags, info
        return "answered without running any code", flags, info
    if not parsed:
        return ("its code never parsed: \\n escaping error" if n_esc else "its code never parsed: other syntax error"), flags, info
    if not defined:
        return ("defined the function under another name" if other else "never defined the function"), flags, info
    if et == "TypeError" and re.search(r"argument|positional|takes|missing|unexpected keyword", em or ""):
        return "hidden tests call it with other arguments", flags, info
    if et and et not in ("AssertionError",) and not (et == "InterpreterError" and "Assertion failed" in (em or "")):
        m = re.search(r"Forbidden function evaluation: '(\w+)'", em or "")
        if m and m.group(1) not in BUILTINS:
            return "calls a helper it never defined", flags, info
        if m or "not allowed" in (em or "") or et == "InterpreterError":
            return "sandbox limitation (code would run in normal Python)", flags, info
        return "crashed on hidden tests (" + et + ")", flags, info
    ex_fail = rec["tests"][0]["exit_code"] != 0
    info["fails_example_test"] = ex_fail
    return ("wrong answer: fails even the example test in the prompt" if ex_fail else "wrong answer: passes the example, fails other hidden tests"), flags, info

def main():
    src, out = sys.argv[1], sys.argv[2]
    os.makedirs(out, exist_ok=True)
    recs = [json.loads(l) for l in open(src) if l.strip()]
    rows = [(r,) + classify(r) for r in recs]
    failed = [x for x in rows if x[1] != "passed"]
    lost = collections.Counter()
    for r, c, _, _ in failed: lost[c] += 1 - r["score"]
    crash_types = collections.Counter(c for _, c, _, _ in failed if c.startswith("crashed"))
    all_runs = [x for r in recs for x in runs(r)]
    esc_runs = sum(ESC in (o or "") for _, o, _ in all_runs)
    # does the model fix the escaping error once it sees it?
    after_esc = collections.Counter()
    for r in recs:
        rs = runs(r)
        for i, (_, o, _) in enumerate(rs):
            if ESC in (o or ""):
                nxt = rs[i + 1][1] if i + 1 < len(rs) else None
                after_esc["no further run" if nxt is None else ("same error again" if ESC in nxt else "next run parsed")] += 1
    by_task = collections.defaultdict(list)
    for r in recs: by_task[r["task_id"]].append(r["score"])
    summary = {
        "attempts": len(recs), "score": round(sum(r["score"] for r in recs) / len(recs), 4),
        "passed_every_test": len(recs) - len(failed), "failed": len(failed),
        "main_cause": collections.Counter(c for _, c, _, _ in failed).most_common(),
        "points_lost_by_cause": sorted(((k, round(v, 1)) for k, v in lost.items()), key=lambda x: -x[1]),
        "crash_types": crash_types.most_common(),
        "flags_in_failed": collections.Counter(f for x in failed for f in x[2]).most_common(),
        "flags_in_passed": collections.Counter(f for x in rows if x[1] == "passed" for f in x[2]).most_common(),
        "code_runs": len(all_runs), "code_runs_with_escaping_error": esc_runs, "after_escaping_error": after_esc.most_common(),
        "attempts_with_escaping_error": sum(any(ESC in (o or "") for _, o, _ in runs(r)) for r in recs),
        "problems": {"total": len(by_task), "solved_all_3": sum(all(s == 1 for s in v) for v in by_task.values()),
                     "solved_1_or_2": sum(any(s == 1 for s in v) and any(s < 1 for s in v) for v in by_task.values()),
                     "solved_none": sum(all(s < 1 for s in v) for v in by_task.values())},
        "turns": sorted(collections.Counter(x[3].get("turns") for x in rows).items(), key=lambda kv: (kv[0] is None, kv[0])),
    }
    ex = collections.defaultdict(list)
    for r, cat, flags, info in failed:
        if len(ex[cat]) < 8:
            rs = runs(r)
            final = next((m.get("content") for m in reversed(r.get("messages", [])) if m.get("role") == "assistant" and m.get("content")), "")
            ex[cat].append({"task_id": r["task_id"], "task": r["prompt"].split("Task:")[-1].split("Example test:")[0].strip()[:300],
                            "example_test": r["test_list"][0], "score": round(r["score"], 3), "flags": flags,
                            "runs": [{"code": (c or "")[:900], "output": (o or "")[-500:]} for c, o, _ in rs[:4]],
                            "final_reply": (final or "")[:500], **info})
    json.dump(summary, open(os.path.join(out, "summary.json"), "w"), indent=1)
    json.dump(ex, open(os.path.join(out, "examples.json"), "w"), indent=1)
    print(json.dumps(summary, indent=1))

if __name__ == "__main__":
    main()
