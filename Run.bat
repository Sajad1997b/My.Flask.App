@echo off
cd /d "%~dp0"
pip install -r requirements.txt -q
start "" pythonw App.py
