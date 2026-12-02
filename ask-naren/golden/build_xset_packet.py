"""Usage: python build_xset_packet.py <with.json> <without.json> <out-prefix>  (converse.py runs)

Pairwise blind packet for the expert questions: for each question, the answer WITH the
experts and WITHOUT, shuffled under A/B, with nothing saying which is which. The speaker name
is masked to "the expert" in BOTH so the reader cannot tell the arms apart by who is named."""
import json, random, re, sys
withf, without, out = sys.argv[1:4]
rng = random.Random(20261202)
def text(r):
    o = r.get("outcome")
    if o == "answered":
        t = r["answer"] + "\n\nQUOTED SOURCE LINE: " + r.get("quote", "")
    elif o == "declined":
        t = "[DECLINED] " + r.get("message", "")
    elif o == "clarify":
        t = "[ASKED BACK] " + r.get("question", "")
    else:
        t = f"[{o}] " + json.dumps(r)[:800]
    return re.sub(r"\b(Naren|Prateek|Paul)\b", "the expert", t)
A = json.load(open(withf)); B = json.load(open(without))
packet, key = [], {}
for i, (a, b) in enumerate(zip(A, B), 1):
    assert a["message"] == b["message"]
    pair = [("with", a["response"]), ("without", b["response"])]
    rng.shuffle(pair)
    cid = f"X{i:02d}"
    packet.append({"case": cid, "question": a["message"],
                   "A": text(pair[0][1]), "B": text(pair[1][1])})
    key[cid] = {"A": pair[0][0], "B": pair[1][0]}
json.dump(packet, open(out + ".packet.json", "w"), indent=1, ensure_ascii=False)
json.dump(key, open(out + ".key.json", "w"), indent=1)
print(len(packet), "cases")
