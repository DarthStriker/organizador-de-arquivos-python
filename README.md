# organizador-de-arquivos-python

Script em Python (só biblioteca padrão, Python 3.9+) que organiza arquivos por tipo,
encontra duplicados por hash e verifica se arquivos foram modificados.

## Uso

```bash
python organizador.py ~/Downloads                     # organiza por categoria (Imagens, Documentos...)
python organizador.py ~/Downloads --simular           # mostra o que faria, sem mover nada
python organizador.py ~/Downloads --por-data          # separa também por ano/mês
python organizador.py ~/Downloads --duplicados        # lista duplicados (SHA-256)
python organizador.py ~/Downloads --duplicados --mover   # move as cópias para Duplicados/
python organizador.py ~/Downloads --registrar --base ~/cofre/downloads.json   # salva os hashes
python organizador.py ~/Downloads --verificar --base ~/cofre/downloads.json   # compara com os hashes salvos
python organizador.py ~/Downloads --verificar --base ~/cofre/downloads.json --mover   # move modificados para Modificados/
python organizador.py ~/Downloads --desfazer          # desfaz a última operação
```

Nada é apagado: duplicados e modificados são apenas movidos, e toda operação pode ser desfeita com `--desfazer`.
