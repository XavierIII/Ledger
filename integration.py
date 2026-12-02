"""Exercise the real HTTP boundaries in a temporary workspace."""
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

def main():
    with tempfile.TemporaryDirectory() as tmp:
        os.environ.update(DATA_DIR=tmp,PORT_OFFSET="100",EXTRACTOR="local")
        from service import call, PORT, Conflict
        from demo import wait
        children = {}
        def start(role):
            proc = subprocess.Popen([sys.executable,"service.py",role],stderr=subprocess.DEVNULL)
            children[role] = proc
            for _ in range(100):
                if proc.poll() is not None:
                    raise RuntimeError(role+" failed to start")
                try:
                    call(role,"health")
                    return
                except OSError:
                    time.sleep(.05)
            raise TimeoutError(role)
        try:
            for role in PORT:
                start(role)
            call("contracts","terms/C",dict(vendor="Atlas",bps=1000))
            call("orders","po/P",dict(contract="C",cap=10000))
            def submit(key,number,amount,vendor="Atlas"):
                body = dict(document=f"Invoice: {number}\nPO: P\nVendor: {vendor}\nGross: {amount}")
                for _ in range(2):
                    call("invoices","job/"+key,body)
                return wait(key,{"review","exception"})
            def approve(key):
                call("invoices","job/"+key+"/approve",{"reviewer":"Demo reviewer"})
                return wait(key,{"approved","exception"})
            job = submit("draw1","ABC","60.05")
            assert job["details"]["retained"] == 601
            assert job["details"]["payable"] == 5404
            children["invoices"].terminate()
            children["invoices"].wait()
            start("invoices")
            assert approve("draw1")["status"] == "approved"
            assert approve("draw1")["status"] == "approved"
            submit("duplicate","abc","1")
            assert "already booked" in approve("duplicate")["details"]["reason"]
            submit("over","XYZ","40")
            assert "remaining" in approve("over")["details"]["reason"]
            assert submit("vendor","BAD","1","Other")["status"] == "exception"
            submit("reject","R","1")
            call("invoices","job/reject/reject",{"reviewer":"Reviewer"})
            try:
                approve("reject")
            except Conflict:
                pass
            else:
                raise AssertionError("Rejected invoice advanced")
            call("invoices","job/reject/feedback",dict(note="Explain retainage earlier"))
            print("HTTP integration checks passed")
        finally:
            for proc in children.values():
                proc.terminate()
                proc.wait()

if __name__ == "__main__":
    os.chdir(Path(__file__).resolve().parent)
    main()
