T0034 EMA offline inference sample (step 120000).
Public API: https://180.76.50.94:18082
Create a personal API key at https://180.76.50.94:18082/services#service-account.
Confirm GET /v1/models lists ap342-t0034-shared-q-ema120000.
Send payload.json to POST /v1/infer with Content-Type: application/json and Authorization: Bearer <API_KEY>.
For Python, install httpx and run:
python api_quickstart.py --model ap342-t0034-shared-q-ema120000 --history sample/history --instruction "Put the green apple into the black basket with the right gripper."
Enter the key when prompted. The script saves results/api-result.json.
The recorded images and historical reference state are for offline API checks.
Full walkthrough: https://180.76.50.94:18082/getting-started/api
