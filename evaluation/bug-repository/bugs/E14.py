import subprocess
def ping(host):
    return subprocess.check_output('ping ' + host, shell=True)
