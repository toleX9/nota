import urllib.request
import urllib.error
import json
import uuid

def test_auth_flow():
    base_url = "http://127.0.0.1:8000/api"
    random_email = f"test_{uuid.uuid4().hex[:6]}@example.com"
    
    # 1. Signup
    print("Testing signup...")
    signup_data = {
        "email": random_email,
        "password": "Password123!",
        "name": "Test User",
        "university": "Test Univ",
        "year": "freshman"
    }
    try:
        req = urllib.request.Request(f"{base_url}/auth/signup", data=json.dumps(signup_data).encode(), headers={'Content-Type': 'application/json'})
        with urllib.request.urlopen(req) as response:
            res_body = json.loads(response.read().decode())
            print("Signup Success. Response:", res_body)
            token = res_body.get('access_token')
    except urllib.error.HTTPError as e:
        print("Signup HTTP Error:", e.code, e.read().decode())
        return
        
    # 2. Access Protected Route
    print("\nTesting protected route /documents...")
    try:
        req2 = urllib.request.Request(f"{base_url}/documents", headers={'Authorization': f'Bearer {token}'})
        with urllib.request.urlopen(req2) as response2:
            print("Protected Route Success. Status:", response2.status)
            print("Response:", response2.read().decode())
    except urllib.error.HTTPError as e:
        print("Protected Route HTTP Error:", e.code, e.read().decode())

if __name__ == "__main__":
    test_auth_flow()
