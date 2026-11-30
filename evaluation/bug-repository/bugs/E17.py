import requests
def pay(url):
    return requests.get(url, verify=False)
