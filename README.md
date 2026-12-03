# Versículo diário

Todo dia, às 7h (horário de Brasília), este repositório gera um versículo com paisagem, no mesmo layout do app Versículos da Manhã, e envia a imagem para um contato do BotConversa.

## Como funciona

1. O GitHub Actions dispara às 06:40 (o GitHub costuma atrasar alguns minutos).
2. O script escolhe um versículo inédito dos bancos geral e de Salmos. Nas datas religiosas, usa o banco da data.
3. Gera a paisagem pela API da OpenAI e monta a imagem final.
4. Publica a imagem na pasta `posts/`, o que cria uma URL pública.
5. Espera até as 07:00 e envia a imagem pela API do BotConversa.
6. Registra o versículo em `usados_envio.txt`. Quando o banco acabar, o ciclo recomeça.

Se a geração da imagem falhar, o versículo é enviado só em texto.

## Configuração (uma vez)

### 1. Criar o repositório
Crie um repositório **público** no GitHub (ex.: `versiculo-diario`) e envie todos os arquivos desta pasta, inclusive a pasta oculta `.github`.

O repositório precisa ser público para que a imagem tenha uma URL acessível pelo WhatsApp. Nenhum dado do contato fica nos arquivos: o id e as chaves ficam nos Secrets.

### 2. Cadastrar os Secrets
Em **Settings > Secrets and variables > Actions > Secrets > New repository secret**:

| Nome | Valor |
|---|---|
| `OPENAI_API_KEY` | chave nova da OpenAI |
| `BOTCONVERSA_API_KEY` | chave do bloco **API** em Configurações > Geral > Integrações do BotConversa (não é a do Zapier) |
| `BOTCONVERSA_SUBSCRIBER_ID` | id do contato no BotConversa |

### 3. Ajustes opcionais
Na aba **Variables** da mesma tela:

| Nome | Padrão | Uso |
|---|---|---|
| `HORARIO_ENVIO` | `07:00` | horário de envio (Brasília) |
| `OPENAI_IMAGE_MODEL` | `gpt-image-2.5-flare` | modelo de imagem |
| `OPENAI_IMAGE_QUALITY` | `medium` | `low`, `medium` ou `high` |
| `MENSAGEM_TEXTO` | vazio | texto enviado logo após a imagem |

### 4. Testar
Em **Actions > Versículo diário > Run workflow**, mantenha "Enviar imediatamente" marcado e clique em **Run workflow**. A imagem deve chegar em cerca de 1 minuto.

## Limites importantes

- **Janela de 24 horas do WhatsApp oficial.** A mensagem só é entregue se o contato tiver escrito nas últimas 24 horas. Fora da janela, ela não chega e a API não avisa. Para cobrir esses dias, é preciso um modelo (template) aprovado com imagem no cabeçalho.
- **Custo.** Uma imagem por dia em qualidade média custa cerca de US$ 1 por mês na OpenAI. O GitHub Actions é gratuito para este uso.
- **Imagens antigas.** As imagens com mais de 30 dias são apagadas da pasta `posts/`.
