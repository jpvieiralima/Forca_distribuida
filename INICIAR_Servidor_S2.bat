@echo off
title Forca - Servidor S2 (:8081)
echo.
echo  ================================================
echo   JOGO DA FORCA - Servidor S2 (porta 8081)
echo  ================================================
echo.
echo  Acesse pelo navegador:
echo    http://localhost:8081
echo.
python "%~dp0server\server.py" 8081 S2 8080
pause
