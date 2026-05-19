@echo off
title Forca - Servidor S1 (:8080)
echo.
echo  ================================================
echo   JOGO DA FORCA - Servidor S1 (porta 8080)
echo  ================================================
echo.
echo  Acesse pelo navegador:
echo    http://localhost:8080
echo.
echo  Para descobrir seu IP: ipconfig
echo  Outros na rede: http://SEU_IP:8080
echo.
python "%~dp0server\server.py" 8080 S1 8081
pause
