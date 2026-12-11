# portwatch.py

Watch a Steam game server's query port (A2S_INFO over UDP) every N ms and log state changes.

## Examples

```sh
python portwatch.py eumedium2.rustafied.com:28018      # every 250 ms
python portwatch.py 195.60.166.150:28018 -v            # IP works too, print every check
```
