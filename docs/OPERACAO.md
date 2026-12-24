# Operação do Upzin Scouts

Site: https://scouts.upzinautoplay.com.br (Render, plano gratuito). Custo mensal: R$ 0.

## Publicar

1. `git push origin main`. O workflow `ci` roda os testes (SQLite e PostgreSQL) e o build Docker.
2. Se o serviço no Render tiver *Auto-Deploy* ligado, ele publica sozinho. Senão: painel do Render >
   serviço `fc27-clubs` > **Manual Deploy > Deploy latest commit**.
3. Confira `https://scouts.upzinautoplay.com.br/health` (`db: ok`).

Comando de início esperado: `python __main__.py both`. As migrações rodam na inicialização.

## Voltar atrás (rollback)

Render > **Events** > escolha o deploy anterior > **Rollback**. As migrações só acrescentam
tabelas e colunas, então a versão anterior continua funcionando com o banco novo. Não apague nada.

## Coleta

`.github/workflows/coleta.yml` chama `POST /tarefas/coletar` a cada ~10 minutos, autenticado pelo
próprio GitHub (OIDC, sem segredo). Cada clube é coletado no máximo a cada 20 minutos; falha de um
não para os outros (espera progressiva de 5 min até 4 h).

- Falha do workflow = site fora, banco fora ou coleta atrasada. O GitHub avisa por e-mail.
- O GitHub pode atrasar agendamentos e desliga workflows de repositórios sem commits há 60 dias
  (chega um e-mail; reative em *Actions*).
- Rodar na mão: *Actions > coleta > Run workflow*.

## Backup

`.github/workflows/backup.yml` baixa todo dia uma cópia **cifrada** do banco e a guarda como
artefato por 60 dias. Só abre com `chave-backup-privada.pem`, que fica **fora do repositório**.
Sem essa chave os backups não servem: guarde uma cópia em outro lugar.

### Restaurar

Baixe o artefato em *Actions > backup*, crie um banco **vazio** e rode:

```bash
python scripts/restore_backup.py backup.bin ../chave-backup-privada.pem "postgresql://usuario:senha@host/banco"
```

O script mostra as contagens por tabela. Depois aponte `DATABASE_URL` para o banco restaurado.

**Prazo do banco:** o PostgreSQL gratuito do Render expira 30 dias após criado (mais 14 de carência)
e é apagado. Se o banco atual for desse tipo, crie outro (por exemplo no Neon, gratuito e sem
expiração), restaure o backup nele e troque `DATABASE_URL`.

## Importar partidas de um banco antigo

```bash
python scripts/import_matches.py data/fc27_clubs.db "postgresql://..."            # simula
python scripts/import_matches.py data/fc27_clubs.db "postgresql://..." --gravar
```

Copia só dados de partidas; contas e ajustes não são tocados.

## Senha esquecida

Com `RESEND_API_KEY` e `EMAIL_FROM` o link vai por e-mail. Sem eles, entre em `/admin`
(conta listada em `ADMIN_EMAILS`), gere o link pelo e-mail do usuário e envie pelo suporte.
