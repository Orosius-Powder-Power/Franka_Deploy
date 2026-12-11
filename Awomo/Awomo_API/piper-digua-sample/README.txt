awomo0.5-piper-digua offline inference sample from T0034 EMA.
Public API: https://180.76.50.94:18082
Create a personal API key at https://180.76.50.94:18082/services#service-account.
Confirm GET /v1/models lists awomo0.5-piper-digua.
Send payload.json to POST /v1/infer with Content-Type: application/json and Authorization: Bearer <API_KEY>.
For Python, install httpx and run:
python api_quickstart.py --model awomo0.5-piper-digua --history sample/history --instruction "Put the green apple into the black basket with the right gripper."
Enter the key when prompted. The script saves results/api-result.json.
The request and Python script send the six default timestamps from the recorded T0034 sample. Use these values when building the offline JSON request.
The recorded images and historical reference state are for offline API checks.
Full walkthrough: https://180.76.50.94:18082/getting-started/api#api-run-digua
