"""Точки входа Makefile для локальной лаборатории Multipass."""

import base64
import fcntl
import hashlib
import ipaddress
import json
import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LAB = ROOT / ".lab"
ANSIBLE = ROOT / "infra/ansible"
NAME_FILE = LAB / "vm-name"
KEY = LAB / "lab-key"
HOST_KEYS = LAB / "known_hosts"
INVENTORY = LAB / "hosts.yml"
VM_NAME_PATTERN = re.compile(r"quotes-lab-[a-f0-9]{12}")
JOB_ID_PATTERN = re.compile(r"[A-Za-z0-9_-]{1,64}")
DEFAULT_URL = "https://quotes.toscrape.com/scroll"
WINDOWS_TCP_PROXY = ROOT / "infra/windows_tcp_proxy.ps1"


def is_wsl2() -> bool:
    release = os.uname().release.lower()
    return "microsoft-standard" in release or "wsl2" in release


def powershell_command(script: str) -> list[str]:
    if not shutil.which("powershell.exe"):
        raise RuntimeError("Для доступа к VM через Windows нужен powershell.exe в PATH WSL2")
    # Windows PowerShell принимает UTF-16LE. stdin остаётся доступен для TCP-потока.
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    return ["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded]


def ssh_transport_options(address: str) -> list[str]:
    if not is_wsl2():
        return []
    try:
        with socket.create_connection((address, 22), timeout=2):
            return []
    except OSError:
        address = str(ipaddress.IPv4Address(address))
        script = WINDOWS_TCP_PROXY.read_text(encoding="utf-8")
        command = powershell_command(f"$targetAddress = '{address}'\n{script}")
        return ["-o", f"ProxyCommand={shlex.join(command)}"]


def windows_http_sha256(address: str, job_id: str) -> str:
    address = str(ipaddress.IPv4Address(address))
    if not JOB_ID_PATTERN.fullmatch(job_id):
        raise ValueError("Недопустимый идентификатор задания")
    script = f"""
$ErrorActionPreference = 'Stop'
try {{
    $request = [Net.WebRequest]::CreateHttp('http://{address}/{job_id}.json')
    $request.Proxy = $null
    $request.AllowAutoRedirect = $false
    $request.Timeout = 5000
    $request.ReadWriteTimeout = 5000
    $response = $request.GetResponse()
    try {{
        if ([int]$response.StatusCode -ne 200) {{
            throw "HTTP $([int]$response.StatusCode)"
        }}
        $response.GetResponseStream().CopyTo([Console]::OpenStandardOutput())
    }} finally {{
        $response.Dispose()
    }}
}} catch {{
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 1
}}
"""
    response = subprocess.run(powershell_command(script), capture_output=True, timeout=8, check=False)
    if response.returncode != 0:
        error = response.stderr.decode(errors="replace").strip()
        raise RuntimeError(f"HTTP-проверка через Windows завершилась с ошибкой: {error}")
    return hashlib.sha256(response.stdout).hexdigest()


def run(
    *argv: str, capture: bool = False, timeout: int | None = None, input_text: str | None = None
) -> subprocess.CompletedProcess:
    return subprocess.run(
        argv, cwd=ROOT, check=True, text=True, capture_output=capture, timeout=timeout, input=input_text
    )


def atomic_write(path: Path, content: str) -> None:
    temporary_path = path.with_name(f"{path.name}.new")
    temporary_path.write_text(content, encoding="utf-8")
    temporary_path.replace(path)


def multipass(*args: str, timeout: int | None = None, input_text: str | None = None) -> str:
    wsl = "microsoft" in os.uname().release.lower()
    executable = "multipass.exe" if wsl else "multipass"
    if not shutil.which(executable):
        raise RuntimeError(f"Не найден {executable}. Проверьте требования к управляющему узлу")
    return run(executable, *args, capture=True, timeout=timeout, input_text=input_text).stdout


def instance(vm_name: str) -> dict | None:
    instances = json.loads(multipass("list", "--format", "json", timeout=30))["list"]
    return next((entry for entry in instances if entry["name"] == vm_name), None)


def vm_name() -> str:
    name = NAME_FILE.read_text(encoding="utf-8").strip()
    if not VM_NAME_PATTERN.fullmatch(name):
        raise RuntimeError("Некорректное имя зарегистрированной VM в .lab/vm-name")
    return name


def prepare_inventory() -> tuple[str, list[str]]:
    LAB.mkdir(mode=0o700, exist_ok=True)
    if not KEY.exists():
        run("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(KEY))

    public_key = KEY.with_suffix(".pub").read_text(encoding="utf-8").strip()
    if not NAME_FILE.exists():
        name = f"quotes-lab-{uuid.uuid4().hex[:12]}"
        if instance(name) is not None:
            raise RuntimeError(f"VM {name} уже существует, она не принадлежит этому запуску")
        atomic_write(NAME_FILE, f"{name}\n")
    name = vm_name()
    machine = instance(name)
    if machine is None or machine["state"] == "Deleted":
        if HOST_KEYS.exists():
            raise RuntimeError("Ранее настроенная VM отсутствует. Выполните make destroy перед пересозданием")
        if machine is not None:
            raise RuntimeError("VM находится в состоянии Deleted. Выполните make destroy")
        template = (ROOT / "infra/cloud-init.yaml").read_text(encoding="utf-8")
        cloud_config = template.replace("__LAB_PUBLIC_KEY__", json.dumps(public_key))
        print(f"Создаётся Ubuntu 24.04 VM {name}", flush=True)
        multipass(
            "launch", "24.04", "--name", name, "--cpus", "2", "--memory", "4G",
            "--disk", "20G", "--cloud-init", "-", "--timeout", "300",
            timeout=330, input_text=cloud_config,
        )
    elif machine["state"] != "Running":
        multipass("start", name, timeout=120)

    multipass("exec", name, "--", "cloud-init", "status", "--wait", timeout=300)
    machine = instance(name)
    if machine is None or not machine.get("ipv4"):
        raise RuntimeError(f"Multipass не вернул IPv4 для {name}")
    address = str(ipaddress.IPv4Address(machine["ipv4"][0]))

    public_host_key = multipass(
        "exec", name, "--", "cat", "/etc/ssh/ssh_host_ed25519_key.pub", timeout=30
    ).strip().split()
    if len(public_host_key) < 2 or public_host_key[0] != "ssh-ed25519":
        raise RuntimeError("VM не предоставила публичный ключ хоста Ed25519")
    expected_entry = f"{name} {' '.join(public_host_key[:2])}\n"
    if HOST_KEYS.exists() and HOST_KEYS.read_text(encoding="utf-8") != expected_entry:
        raise RuntimeError("Публичный ключ SSH зарегистрированной VM изменился")
    atomic_write(HOST_KEYS, expected_entry)
    ssh_options = [
        "-o", "StrictHostKeyChecking=yes",
        "-o", "IdentitiesOnly=yes",
        "-o", f"UserKnownHostsFile={json.dumps(str(HOST_KEYS), ensure_ascii=False)}",
        "-o", f"HostKeyAlias={name}",
        "-o", "BatchMode=yes",
    ]
    transport_options = ssh_transport_options(address)
    if transport_options:
        print(f"TCP {address}:22 недоступен из WSL2, используется подключение через Windows", flush=True)
    ssh_options.extend(transport_options)
    inventory = {"lab": {"hosts": {"quotes_vm": {
        "ansible_host": address,
        "ansible_ssh_private_key_file": str(KEY),
        "ansible_ssh_common_args": shlex.join(ssh_options),
        "lab_public_key": public_key,
    }}}}
    # JSON является допустимым YAML и сохраняет экранирование путей и ключей.
    atomic_write(INVENTORY, json.dumps(inventory, indent=2) + "\n")
    print(f"VM {name} получила адрес {address}", flush=True)
    return address, ssh_options


def playbook(name: str, **variables: str | int) -> None:
    if not INVENTORY.is_file():
        raise RuntimeError("Сначала выполните make provision")
    os.environ["ANSIBLE_CONFIG"] = str(ANSIBLE / "ansible.cfg")
    run(
        "ansible-playbook", "-i", str(INVENTORY), str(ANSIBLE / "playbooks" / f"{name}.yml"),
        "--extra-vars", json.dumps(variables),
    )


def provision() -> None:
    address, ssh_options = prepare_inventory()
    admin = subprocess.run(
        ["ssh", *ssh_options, "-o", "ConnectTimeout=8", "-i", str(KEY), f"admin@{address}",
         "id", "-un"],
        capture_output=True,
        text=True,
        errors="replace",
        check=False,
        timeout=15,
    )
    if admin.returncode != 0:
        playbook("bootstrap")
    elif admin.stdout.strip() != "admin":
        raise RuntimeError("SSH-соединение не подтвердило имя пользователя admin")
    playbook("site")


def submit() -> None:
    job_id = uuid.uuid4().hex
    url = os.environ.get("URL") or DEFAULT_URL
    print(f"Задание {job_id} для {url}", flush=True)
    playbook("jobs", lab_job_id=job_id, lab_job_url=url)
    atomic_write(LAB / "job-id", f"{job_id}\n")
    print(f"Проверьте результат командой make verify JOB_ID={job_id}")


def verify() -> None:
    job_id = os.environ.get("JOB_ID") or (LAB / "job-id").read_text(encoding="utf-8").strip()
    if not JOB_ID_PATTERN.fullmatch(job_id):
        raise ValueError("JOB_ID должен содержать до 64 латинских букв, цифр, дефисов и подчёркиваний")
    timeout = int(os.environ.get("VERIFY_TIMEOUT") or "180")
    if timeout <= 0:
        raise ValueError("VERIFY_TIMEOUT должен быть положительным")
    playbook("verify", lab_job_id=job_id, lab_verify_timeout=timeout, lab_wsl2=is_wsl2())


def destroy() -> None:
    if NAME_FILE.is_file():
        name = vm_name()
        if instance(name) is not None:
            # --purge применяется только к указанной VM, без очистки остальных экземпляров.
            multipass("delete", "--purge", name, timeout=120)
    if LAB.exists():
        shutil.rmtree(LAB)


def main() -> None:
    os.umask(0o077)
    operation = sys.argv[1]
    if operation == "windows-http-sha256":
        # Эту проверку запускает локальная задача Ansible внутри уже взятой блокировки.
        print(windows_http_sha256(*sys.argv[2:]))
        return
    lock_dir = Path(tempfile.gettempdir()) / f"quotes-lab-{os.getuid()}"
    lock_dir.mkdir(mode=0o700, exist_ok=True)
    lock_path = lock_dir / hashlib.sha256(os.fsencode(ROOT)).hexdigest()
    with lock_path.open("a", encoding="utf-8") as lock:
        # Fault-test временно останавливает воркер, поэтому операции в одном checkout
        # выполняются последовательно.
        fcntl.flock(lock, fcntl.LOCK_EX)
        commands = {
            "provision": provision,
            "deploy": lambda: playbook("deploy"),
            "run": submit,
            "verify": verify,
            "fault-test": lambda: playbook("fault_test"),
            "destroy": destroy,
        }
        commands[operation]()


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        if error.stderr:
            print(error.stderr.strip(), file=sys.stderr)
        raise SystemExit(f"Команда {error.cmd[0]} завершилась с кодом {error.returncode}") from error
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as error:
        raise SystemExit(str(error)) from error
