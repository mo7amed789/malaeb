"""Payment layer. One interface, one PROVIDER setting. Stub only: no keys, no network.
A real adapter (Paymob, Kashier, ...) implements create_payment() and returns a checkout URL;
the gateway's webhook then calls the same mark_paid / mark_failed used by the stub screen."""
import uuid
PROVIDER = "stub"
class StubProvider:
    name = "stub"
    local_simulator = True   # the /pay page shows pay / fail buttons only for the stub
    def create_payment(self, amount_egp, reference):
        return {"provider": self.name, "reference": reference, "amount": amount_egp,
                "status": "pending", "id": uuid.uuid4().hex[:10], "checkout_url": None}
ADAPTERS = {"stub": StubProvider}
def get_provider(): return ADAPTERS[PROVIDER]()
