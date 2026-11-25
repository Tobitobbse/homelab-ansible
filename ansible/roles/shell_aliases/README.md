# shell_aliases

Deploys `ansible/files/bash_aliases.sh` to every interactive shell (sourced from
`/etc/bash.bashrc`, which covers login and non-login shells) and then asks a real interactive shell
whether it knows every alias the file defines. The alias names are read from the file itself, so a
new alias is covered by the check without a second list.
