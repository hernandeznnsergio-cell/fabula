#!/usr/bin/env python3
"""Provision the single owner account without putting its password in source."""

import getpass

from app import OWNER_EMAIL, init_db, owner_setup


def main():
    init_db()
    email = OWNER_EMAIL or input("Correo del propietario: ").strip()
    password = getpass.getpass("Nueva contraseña del propietario (mínimo 14 caracteres): ")
    confirmation = getpass.getpass("Repite la contraseña: ")
    if password != confirmation:
        raise SystemExit("Las contraseñas no coinciden.")
    try:
        owner_setup(email, password)
    except ValueError as error:
        raise SystemExit(str(error)) from error
    print(f"Cuenta de propietario configurada para {email}. La contraseña no se muestra.")


if __name__ == "__main__":
    main()
