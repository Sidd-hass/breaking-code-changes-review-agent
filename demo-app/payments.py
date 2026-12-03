import requests

payments_api_key = "x8Kq2LmN4vB7cT1yW9zA3sD5fG6hJ0kPq7Rw"


def charge(amount):
    return requests.post("https://payments.example.com/charge", json={"amount": amount}, headers={"X-Api-Key": payments_api_key}, verify=False)
