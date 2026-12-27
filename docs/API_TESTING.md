# Postman walkthrough

1. Start the configured LLM and API as described in README.
2. Import postman/OpsAgent.postman_collection.json. Collection variable base_url defaults to http://127.0.0.1:8000.
3. Health and List Tools. Run a read-only objective, then view its status/trace.
4. Start a conditional Payment incident on SC004. The script stores run_id, run_token and approval_id from the returned response.
5. Review the approval arguments. If the response is waiting_approval, choose either Approve or Reject manually. Do not run both in sequence or use Collection Runner to approve automatically. Repeat the same decision to verify idempotent state; a conflicting decision yields HTTP 409.
6. Get Status / Trace after the decision. For a negative token test change X-Run-Token to an incorrect value, expect HTTP 403.
7. Run Resume only if a prior execution was interrupted and is no longer leased; waiting approval is not bypassed.

The API does not promise a particular final answer from a real model; inspect execution evidence. Tests with scripted LLM provide deterministic coverage. Collection variables contain a run capability while testing; do not export populated tokens publicly.
