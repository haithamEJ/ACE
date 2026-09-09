# ACE — Asservissement de Température

IHM Python permettant de communiquer avec le système d'asservissement de température via une liaison série.

## Fonctionnalités

- Connexion à un port série
- Envoi de la consigne de température
- Configuration des paramètres PID (`Kp`, `Ki`, `Kd`)
- Contrôle du ventilateur
- Affichage en temps réel de la température
- Affichage de la consigne et du PWM
- Enregistrement des données au format CSV

## Installation

### Ubuntu / Debian

Installer Python et les dépendances système :

sudo apt update
sudo apt install python3 python3-tk python3-numpy python3-matplotlib python3-serial

### Windows

1. Installer Python depuis le site officiel :
   https://www.python.org/downloads/

   Lors de l'installation, cocher **Add Python to PATH**.

2. Ouvrir un terminal dans le dossier du projet.

3. Installer les dépendances :

py -m pip install -r requirements.txt

POur lancer :
py ihm/main.py
