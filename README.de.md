# homelab-ansible

![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)
![ansible-core 2.16+](https://img.shields.io/badge/ansible--core-2.16%2B-informational.svg)
![Ziele: Ubuntu LTS / Debian](https://img.shields.io/badge/Ziele-Ubuntu%20LTS%20%7C%20Debian-lightgrey.svg)

*English: [README.md](README.md)*

**Ansible für einen kleinen RKE2-Kubernetes-Cluster auf Proxmox-VMs**, mit optionalen Lastverteilern
und der Einrichtung der Hosts drumherum. Die Rollen prüfen ihre Voraussetzungen, bevor sie etwas
ändern, und das Ergebnis danach; passt etwas nicht, halten sie an und sagen, warum.

Sehenswert: eine Firewall-Rolle, die die SSH-Verbindung behält, über die sie eingespielt wird; eine
Wartung der Lastverteiler, die wartet, bis der Partner die virtuelle Adresse hält; ein
SSH-Schlüsselverzeichnis in git; und Testsuiten, die auch absichtlich beschädigte Kopien des Codes
laufen lassen.

Dieses Repository ist ein kuratierter, erzeugter Auszug aus einem größeren privaten
Infrastruktur-Repository. Jeder Abgleich kommt als ein Commit auf dem vorigen.

## Inhalt

- [Architektur](#architektur)
- [Leitgedanken](#leitgedanken)
- [Rundgang](#rundgang)
- [Rollen](#rollen)
- [Schnellstart](#schnellstart)
- [Grundsätze](#grundsätze)
- [Tests](#tests)
- [Aufbau des Repositorys](#aufbau-des-repositorys)
- [Mitmachen, Sicherheit, Lizenz](#mitmachen-sicherheit-lizenz)

## Architektur

![Architektur: ein Verwaltungsrechner spielt die Rollen über SSH auf Lastverteiler, einen RKE2-Cluster mit repliziertem Speicher und die Hosts drumherum](docs/img/architecture.svg)

Alles andere ist optional und unabhängig vom Rest: Lastverteiler mit virtueller Adresse vor der API,
ein Zeitserver, einfache VMs mit Host-Firewall, Tang zum Entsperren von Platten, ein Quorum-Zeuge für
einen Hypervisor-Cluster, ein Verify-Job auf dem Sicherungsserver und Rancher auf einem eigenen
Cluster. Die Rollentabelle unten nennt sie; das Beispielinventar hat leere Gruppen für die, die es
nicht nutzt.

## Leitgedanken

![Leitgedanken: aus dem Repository wiederherstellbar, Cattle statt Pets, Prüfungen vor jedem Rollout, ein Fehler der KI kostet keine Daten, Geheimnisse bleiben beim Besitzer](docs/img/principles.svg)

## Rundgang

![Rundgang: Änderung, Tests, Syntaxprüfung, Lint, eigene CI, Vorschau, Rollout, Zurücklesen](docs/img/walkthrough.svg)

Die Bilder werden von einem Skript im privaten Quell-Repository erzeugt, folgen der hellen oder dunklen
Einstellung deines Browsers und stehen still, wenn du reduzierte Bewegung wünschst. Ihre Beschriftung ist
englisch.

## Rollen

| Bereich | Rolle | Was sie tut | Getestet durch | Bemerkenswerte Technik |
|---|---|---|---|---|
| Cluster | `rke2_common`, `rke2_server`, `rke2_agent` | Voraussetzungen der Knoten; der erste Server legt den Cluster an, weitere Server und Agents treten einzeln bei | Offline-Tests der Kubelet-Schwellen und der Handler-Unit | Kubelet-Plattenschwellen werden **vor** dem Schreiben gegen die echte Platte gerechnet |
| Cluster | `artifact_proxy_gate` | Lässt containerd und die Downloads je Host über einen Cache-Proxy laufen, erst nachdem der Proxy nachweislich liefert | Zusicherungen zur Laufzeit | verweigert die Umstellung, statt still schlechter zu werden |
| Cluster | `rke2_etcd_unwedge`, `rke2_etcd_offsite` | Ein Wächter, der etcd befreit, wenn `rke2-server` hängt; ein Timer, der die etcd-Snapshots vom Cluster wegkopiert | Zusicherungen zur Laufzeit | weigert sich auf einem Host ohne RKE2-Server und auf einem Kernel ohne den Wartekanal, den er sucht |
| Cluster | `qemu_guest_agent` | Der Gast-Agent des Hypervisors | Zusicherungen zur Laufzeit | der Agent wird zurückgelesen und über die API des Hypervisors angesprochen |
| Cluster | `longhorn` | Replizierter Blockspeicher über `helm_release` | Zurücklesen nach der Installation | festgelegte Einstellungen gegen das, was der Cluster meldet |
| Cluster | `local_path_storage`, `cloudnative_pg`, `vertical_pod_autoscaler` | Der Local-Path-Provisioner auf eigener Datenplatte; der CloudNativePG-Operator; ein lesender VPA-Recommender | Zurücklesen nach der Installation | Speicher wird mit einem echten Claim geprüft: ein Pod schreibt, der Knoten muss genau diese Datei halten; die Operatoren prüfen, ob die API ihre Typen ausliefert |
| Cluster | `rancher`, `rancher_import` | Optional: Rancher über `helm_release` auf einem eigenen Verwaltungscluster; ein untergeordneter Cluster wird angebunden | Zurücklesen nach der Installation | verweigert die Anmeldung eines Clusters, dessen API nicht antwortet |
| Cluster | `loki` | Loki als Log-Speicher über `helm_release` | Zurücklesen nach der Installation | verweigert die Installation, solange Namespace und StorageClass fehlen |
| Cluster | `helm_release`, `kubectl_apply`, `k8s_tools` | Idempotente Helm-Releases; `kubectl apply --server-side` mit Diff vorab; fest gepinnte Client-Werkzeuge mit Prüfsummen | `k8s-prune-generated.py --self-test` | `changed` nur, wenn sich im Cluster wirklich etwas geändert hat |
| Rand | `haproxy_lb` | HAProxy + keepalived für API und Ingress | Zusicherungen zur Laufzeit (VIP genau einmal gehalten) | kein Lastverteiler geht herunter, bevor das Paar **zur Ruhe gekommen** ist: die VIP auf genau einem, dem erwarteten, bestätigt durch mehrere aufeinanderfolgende Lesungen |
| Rand | `ca_trust`, `vm_certificate` | Die Cluster-CA im System-Trust-Store; ein Zertifikat daraus für einen Dienst außerhalb des Clusters | Zusicherungen zur Laufzeit | wartet, bis cert-manager die eben angewendete Fassung signiert hat, und prüft dann die Namen, die das Zertifikat wirklich trägt |
| Rand | `qdevice_witness`, `pbs_verify_job` | Ein corosync-QDevice-Zeuge für einen Hypervisor-Cluster aus zwei Knoten; ein Verify-Job des Backup-Servers als Code | Zusicherungen zur Laufzeit | Zurücklesen: qnetd muss lauschen; der Job auf dem Server wird neu geplant und muss dem Code gleichen |
| Hosts | `common`, `shell_aliases` | Grundausstattung: Platte vergrößern, Datenplatte über stabile Kennung, fstrim, sshd-Härtung; Shell-Aliase für jede interaktive Shell | Offline-Tests je Task-Datei | Passwort-Anmeldung wird nur geschlossen, wo der verbundene Benutzer einen Schlüssel hat, danach aus `sshd -T` zurückgelesen |
| Hosts | `host_firewall` | nftables-Freigabeliste für eingehende Verbindungen, in eigener Tabelle | Zusicherungen zur Laufzeit | **kann nicht aussperren**: die eigene SSH-Quelle muss erlaubt sein, ein Rücksetz-Timer ist scharf, eine **neue** SSH-Verbindung muss durchkommen |
| Hosts | `users`, `ssh_keys` | Konten aus einer Liste; ein Schlüsselpaar je Verbindung | Zusicherungen zur Laufzeit | `authorized_keys` wird auf **genau** das committete Verzeichnis gesetzt; die git-Historie ist die Zugriffshistorie |
| Hosts | `node_exporter` | node_exporter mit Textfile-Sammlern: installierte Pakete, fehlgeschlagene Units, Ablauf von Zertifikaten | Offline-Suiten mit Attrappen und Mutanten | ein Sammler, der nicht lesen kann, meldet den Fehler, nie einen stillen gesunden Wert |
| Hosts | `auto_patch` | Unbeaufsichtigte Sicherheitsupdates mit Neustart | Test des Patch-Alters | bewiesen über `apt-config dump`, nicht durch Vertrauen in die Konfigurationsdatei |
| Hosts | `ntp_server`, `ntp_client` | chrony als Zeitserver für das Netz; Clients, die ihn nutzen | Zusicherungen zur Laufzeit | fragt chronyd, ob die Quellen antworten, nicht ob die Unit läuft |
| Hosts | `log_volume` | Verlegt `/var/log` in Phasen auf ein eigenes Volume | Zurücklesen bei jedem Schritt | eine Platte wird nur beschrieben, wenn sie nachweislich leer ist; gelöscht wird erst, wenn eine Prüfsumme beweist, dass das Archiv dem Original gleicht |
| Hosts | `apt_signing_key`, `apt_hashicorp`, `docker` | Ein apt-Schlüssel des Herstellers, nur installiert, wenn sein Fingerabdruck zur Vorgabe passt; das HashiCorp-Repository; Docker CE | Zusicherungen zur Laufzeit | die Schlüsseldatei darf **genau** den freigegebenen Hauptschlüssel enthalten: ein zweiter Schlüssel neben dem richtigen stoppt den Lauf |
| Hosts | `tang` | Tang für netzgebundene Plattenverschlüsselung | Zusicherungen zur Laufzeit | nur für seine Clients erreichbar (systemd `IPAddressAllow`); Schlüssel einmal erzeugt, nie ersetzt |

Jede Rolle hat eine README.md, die erklärt, was sie tut und warum; `defaults/main.yml` nennt ihre Eingaben.

## Schnellstart

Voraussetzungen: ein Verwaltungsrechner mit **ansible-core 2.16+** und Python 3.10+; Zielsysteme mit
**einem aktuellen Ubuntu-LTS-Release** (die Proxmox- und Sicherungs-Hosts sind Debian-basiert, wie ausgeliefert).

```bash
pip install ansible-core ansible-lint pyyaml
git clone <dieses Repository> && cd homelab-ansible/ansible
ansible-galaxy collection install -r requirements.yml

cp -r inventory/example inventory/mine          # hosts.yml und group_vars/ anpassen
ansible-vault create inventory/mine/group_vars/all/vault.yml
#   rke2_token, haproxy_vrrp_password, rancher_bootstrap_password, ...
# In inventory/mine/group_vars/all/vars.yml rke2_version und die getesteten Werkzeugversionen setzen: die Rollen bringen keine mit.

# Erst die Vorschau mit --check --diff, dann ohne.
ansible-playbook -i inventory/mine/hosts.yml playbooks/ssh-keys.yml --check --diff
ansible-playbook -i inventory/mine/hosts.yml playbooks/hosts.yml --ask-vault-pass --check --diff
```

Die Playbooks in der Reihenfolge, in der ein neuer Aufbau sie braucht:

| Playbook | Hosts | Was |
|---|---|---|
| `ssh-keys.yml` | Verwaltungsrechner | ein Schlüsselpaar je Verbindung, öffentliche Hälften ins Verzeichnis (committen) |
| `hosts.yml` | alle VMs und Infrastruktur-Hosts | Grundausstattung, Konten, Zeit, Metriken, Firewall, Patchen, Tang |
| `loadbalancers.yml` | `load_balancers` | HAProxy + keepalived |
| `rke2.yml` | `rke2_servers`, `rke2_agents` | der Cluster |
| `cluster-addons.yml` | Verwaltungsrechner | Longhorn |
| `platform.yml` | Verwaltungsrechner | Cluster-Zusätze: Speicher, Operatoren, Rancher, Logging |
| `certificates.yml` | Verwaltungsrechner, VMs | Vertrauen in die Cluster-CA und Zertifikate für Dienste außerhalb des Clusters |
| `ntp.yml`, `tang.yml` | `time_servers`, `unlock_servers` | Zeit und netzgebundene Plattenentsperrung für sich allein |
| `update.yml`, `reboot.yml` | verwaltete VMs | Paketupdates und Neustarts, ein Host nach dem anderen |
| `optional.yml` | je Play: `rke2_servers`, VMs, `firewalled`, `qdevice`, `backup_servers` | nur über Tags: etcd-Sicherung und -Wächter, local-path-Speicher, Gast-Agent, Quorum-Zeuge, Docker, Verify-Job der Sicherung |
| `aliases.yml` | verwaltete VMs | Shell-Aliase |
| `log-volume.yml` | eine VM je Lauf (`--limit`) | `/var/log` auf ein eigenes Volume, Phase für Phase (`--tags prepare`, `activate`, `adopt`, `purge`) |
| `apt-hashicorp.yml` | Verwaltungsrechner | das HashiCorp-apt-Repository mit fest gepinntem Schlüssel |

Das Beispielinventar nutzt `home.arpa`-Namen und Dokumentationsadressen (`192.0.2.0/24`); nichts
darin erreicht eine echte Maschine.

## Grundsätze

Die Rollen folgen demselben Muster. Ein Lauf beginnt mit Zusicherungen über die Umgebung, und solange
eine davon scheitert, wird nichts geschrieben. Tasks, die nur Informationen sammeln, laufen auch unter
`--check`, deshalb zeigt eine Vorschau echte Werte statt Platzhalter. Nach einer Änderung liest die
Rolle den Zustand am System selbst zurück (das aktive nftables-Regelwerk, die wirksame
apt-Konfiguration, die Quellenliste von chronyd, Objekte im Cluster) und scheitert mit einer
Erklärung, wenn er abweicht. Passwörter und Tokens kommen aus Ansible Vault und bleiben aus der
Ausgabe der Tasks heraus. Jedes Rollenverzeichnis hat eine README, die die Entscheidungen erklärt.

## Tests

- **Syntax und Lint:** `ansible-playbook --syntax-check` für jedes Playbook gegen das
  Beispielinventar und `ansible-lint` (Profil und bewusst akzeptierte Ausnahmen in
  `ansible/.ansible-lint` und `ansible/.ansible-lint-ignore`).
- **Offline-Tests der Rollen** unter `ansible/roles/*/tests/`: reines Python, kein Zielhost nötig.
  Viele lassen den echten Code der Rolle gegen Attrappen von `dpkg`, `systemctl` und den
  Plattenwerkzeugen laufen, und einige auch **Mutanten**, Kopien des Codes ohne eine Absicherung, die
  die Suite bemerken muss.
- **Eingebaute Prüfungen:** Der Prüfer des Artefakt-Proxys und das Aufräumen der ConfigMaps lassen
  ihre eingebauten Testfälle laufen, bevor sie messen oder löschen, und halten an, wenn einer scheitert.
- **Probelauf:** Die Rollen sind so geschrieben, dass `--check --diff` eine brauchbare Vorschau gibt.

Alle Offline-Tests vom Wurzelverzeichnis aus:

```bash
for t in $(find ansible/roles -path '*tests*' -name '*.py'); do python3 -I "$t" || echo "FAILED: $t"; done
python3 scripts/prom.py --self-test
python3 scripts/k8s-prune-generated.py --self-test
```

## Aufbau des Repositorys

```
ansible/
  ansible.cfg, requirements.yml, .ansible-lint, .ansible-lint-ignore
  inventory/example/      hosts.yml und group_vars/ mit Dokumentationsadressen
  playbooks/              die Playbooks aus der Tabelle oben
  roles/                  ein Verzeichnis je Rolle mit README.md, tests/ neben dem Code
  files/authorized_keys/  das Verzeichnis der öffentlichen Schlüssel (README darin)
scripts/                  Prüfungen und Helfer für das Repository, jeweils mit --self-test
```

## Mitmachen, Sicherheit, Lizenz

Verbesserungen sind willkommen, siehe [CONTRIBUTING.md](CONTRIBUTING.md). Schwachstellen bitte
vertraulich melden, siehe [SECURITY.md](SECURITY.md). Lizenz: MIT, siehe [LICENSE](LICENSE).
