from itertools import combinations


def similarity(result, files):
    owners = {fid: str(row["submission_id"]) for fid, row in files.items()}
    scopes = {owners[fid]: row["scope"] for fid, row in files.items()}
    errors = {}
    pairs = {(a, b): {"a": a, "b": b, "value": None, "details": {}, "fragments": []}
             for a, b in combinations(sorted(scopes), 2) if "target" in (scopes[a], scopes[b])}
    # Значение пары архивов — покрытие меток, посчитанное движком (result.archives).
    archive_scores = {(p["a"], p["b"]): p for p in result["archives"]}

    for match in result["pairs"]:
        left, right = match["a"], match["b"]
        a, b = owners[left], owners[right]
        if a == b:
            continue
        if match["value"] is None:
            code = match["reason"]["code"]
            if code not in ("NOT_PARSED_A", "NOT_PARSED_B", "NOT_PARSED_BOTH"):
                raise ValueError("Unexpected comparison failure")
            if code != "NOT_PARSED_B":
                errors[a] = left
            if code != "NOT_PARSED_A":
                errors[b] = right
            continue
        sides = ("a", "b")
        if a > b:
            a, b = b, a
            sides = ("b", "a")
        pair = pairs[a, b]
        for fragment in match["fragments"]:
            linked = {}
            for side, source in zip(("a", "b"), sides):
                fid = match[source]
                start, end = fragment[source]
                if end > files[fid]["lines"]:
                    raise ValueError("Fragment outside source")
                linked[side] = {"fileId": fid, "startLine": start, "endLine": end}
            pair["fragments"].append(linked)

    for (a, b), pair in pairs.items():
        if a in errors or b in errors:
            side = "BOTH" if a in errors and b in errors else "A" if a in errors else "B"
            pair.update(value=None, reason={"code": "NOT_PARSED_" + side}, fragments=[], details={})
        else:
            scored = archive_scores.get((a, b))
            if scored is None:
                raise ValueError("Missing comparison")
            pair.update(value=scored["value"], details=scored["details"])
    return {"params": result["params"], "pairs": list(pairs.values()), "errors": errors}


def ai_score(result, sources):
    total = 0
    suspicious = []
    for file in result["files"]:
        fid = file["submissionId"]
        if file["status"] != "ok":
            return None, [], file["reason"]["code"], fid
        total += file["score"] * len(sources[fid])
        suspicious.extend({"fileId": fid, "startByte": span["startIndex"], "endByte": span["endIndex"],
                           "confidence": span["confidence"]} for span in file["suspicious"])
    return total / sum(map(len, sources.values())), suspicious, None, None
