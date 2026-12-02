import argparse
import json
import time
from uuid import uuid4
from service import call

def wait(key, states):
    for _ in range(500):
        job = call("invoices","job/"+key)
        if job["status"] in states:
            return job
        time.sleep(.1)
    raise TimeoutError(key)

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action",choices=["submit","show","approve","reject","feedback"])
    parser.add_argument("key",nargs="?")
    parser.add_argument("value",nargs="?")
    args = parser.parse_args()
    if args.action == "submit":
        suffix = uuid4().hex[:10]
        key, po, contract = "draw-"+suffix, "PO-"+suffix, "terms-"+suffix
        call("contracts","terms/"+contract,dict(vendor="Piedmont Concrete",bps=1000))
        call("orders","po/"+po,dict(contract=contract,cap=15000000))
        doc = (f"Foundation pour, building B\nVendor: Piedmont Concrete\n"
               f"Invoice: INV-{suffix}\nPurchase order: {po}\nGross amount: $48,000.00")
        call("invoices","job/"+key,{"document":doc})
        result = wait(key,{"review","exception"})
    else:
        if not args.key:
            parser.error("Provide the submission key")
        path = "job/"+args.key
        if args.action == "show":
            result = call("invoices",path)
        else:
            if not args.value:
                parser.error("Provide a reviewer name or feedback note")
            field = "note" if args.action == "feedback" else "reviewer"
            result = call("invoices",path+"/"+args.action,{field:args.value})
            if args.action == "approve":
                result = wait(args.key,{"approved","exception"})
    print(json.dumps(result,indent=2))
