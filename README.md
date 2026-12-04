# ACE — Asservissement de température

Interface homme-machine (IHM) développée en Python permettant de piloter un système thermique basé sur une carte STM32 via une liaison série UART.

## Fonctionnalités

### Mode manuel

- Commande du rapport cyclique du PWM (0 à 100 %).
- Affichage de la température mesurée et théorique en fonction du temps.
- Affichage de la puissance moyenne estimée en fonction du temps.

### Mode automatique

- Configuration de la consigne de température.
- Régulation de la température par un correcteur PI embarqué sur le STM32.
- Affichage de la température mesurée et de la consigne en fonction du temps.
- Affichage de l'évolution du rapport cyclique en fonction du temps.

### Fonctionnalités communes

- Détection et connexion aux ports série.
- Communication bidirectionnelle avec le STM32.
- Affichage en temps réel de la température, du courant moyen, de la puissance et du rapport cyclique.
- Démarrage, arrêt et reprise des séances.
- Enregistrement des mesures dans une base de données SQLite.
- Consultation de l'historique des séances.
- Export des données au format CSV.

## Installation

### Ubuntu / Debian

Installer Python et les dépendances :

```bash
sudo apt update
sudo apt install python3 python3-tk python3-numpy python3-matplotlib python3-serial
```

En cas de problème de permission sur le port série :

```bash
sudo usermod -aG dialout $USER
```

Se déconnecter puis se reconnecter à sa session pour appliquer la modification.

### Windows

1. Installer Python depuis https://www.python.org/downloads/
2. Cocher **Add Python to PATH** lors de l'installation.
3. Ouvrir un terminal dans le dossier du projet.
4. Installer les dépendances :

```bash
py -m pip install -r requirements.txt
```

## Lancement de l'IHM

Depuis le dossier racine du projet :

### Linux

```bash
python3 ihm/main.py
```

### Windows

```bash
py ihm/main.py
```

## Utilisation

1. Connecter la carte STM32 à l'ordinateur via USB.
2. Lancer l'IHM.
3. Sélectionner le port série correspondant à la carte.
4. Établir la connexion.
5. Sélectionner le mode manuel ou automatique.
6. Configurer les paramètres et démarrer la séance.
7. Arrêter la séance et exporter les données si nécessaire.

## Configuration de la liaison série

- Baud rate : 115200 bauds
- Bits de données : 8
- Parité : aucune
- Bits de stop : 1
