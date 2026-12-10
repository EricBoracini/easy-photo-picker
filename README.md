# Easy Photo Picker

Projeto de aplicativo desktop para seleção simples de fotografias.

Aplicativo para Windows com grade, lista, visualização individual, bandeiras, estrelas, cores, filtros, metadados e organização das fotos selecionadas. Todo o processamento acontece localmente.

O aplicativo compilado será distribuído pela seção **Releases** deste repositório. Extraia o ZIP inteiro e abra `Easy Photo Picker.exe`, mantendo a pasta `_internal` ao lado.

## Usar o aplicativo

Abra `dist\Easy Photo Picker\Easy Photo Picker.exe` ou `Start-Easy-Photo-Picker.cmd`. A distribuição contém o Python e as bibliotecas; não exige instalar dependências para usar. Mantenha o executável junto da pasta `_internal`.

1. Clique em **Abrir pasta**. A leitura considera os arquivos diretamente nessa pasta, sem percorrer subpastas.
2. Use Grade, Lista ou Individual. Duplo clique abre a foto individual. A faixa inferior acompanha o filtro atual.
3. Marque fotos com `C` (picked), `X` (rejeitada), `U` (limpar bandeira), `1–5` (estrelas) e `0` (limpar estrelas).
4. Cores: `6` vermelho, `7` amarelo, `8` verde, `9` azul, `Shift+9` roxo e `Shift+0` sem cor. Os botões oferecem as mesmas ações.
5. Combine filtros de bandeira, estrelas e cor. Várias cores usam OU; categorias diferentes usam E.
6. Use `Ctrl+clique` ou `Shift+clique` para múltipla seleção. `Ctrl+A` seleciona todas as fotos do filtro atual. As marcações e ações se aplicam às selecionadas.
7. Clique com o **botão direito** ou em **Organizar fotos** para finalizar a seleção.

## Remover, excluir, mover e copiar

| Ação | Resultado |
|---|---|
| Remover apenas do aplicativo | Esconde as fotos desse catálogo local; preserva os arquivos na pasta e as marcações |
| Excluir do disco (Lixeira) | Pede confirmação com quantidade e lista; solicita reciclagem ao Windows e recusa exclusão permanente |
| Mover selecionadas | Escolhe uma pasta e confirma; copia com sincronização e só depois remove a origem; preserva as marcações no novo caminho |
| Copiar selecionadas | Escolhe uma pasta e confirma; preserva a origem e replica as marcações para o novo caminho |

No seletor de destino, use **Nova pasta** para criar a pasta de edição. Arquivos com nomes existentes não são sobrescritos. Falhas são relatadas individualmente, sem impedir os demais arquivos. O botão **Parar** interrompe o lote após o arquivo atual. Se uma movimentação falhar apenas ao remover a origem, a cópia concluída permanece no destino e o erro é apresentado.

Para recuperar fotos removidas apenas do aplicativo, use **••• → Restaurar fotos removidas deste aplicativo** na pasta original. Para recuperar fotos excluídas do disco, use a Lixeira do Windows. Não há comando de exclusão permanente no app.

Exemplo: filtre **Picked**, pressione `Ctrl+A`, abra **Organizar fotos → Mover selecionadas para outra pasta** e escolha a pasta onde começará as edições. Para preservar a pasta original como backup, escolha **Copiar**.

## Visualização

`G`: grade · `L`: lista · `E`: individual · setas esquerda/direita: navegar.

`F` alterna tela cheia em qualquer visualização; `Esc` sai. Mover o mouse revela o botão inferior direito, que desaparece após inatividade. `B` ou o botão **◐** alterna o fundo **preto → cinza → branco** da foto individual, na janela ou em tela cheia. A preferência fica salva. O botão **?** mostra o guia completo.

## Metadados — painel direito

Clique na **setinha na borda direita** ou pressione **I** para abrir/fechar o painel. Arraste a divisória para ajustar sua largura. A escolha de mostrar o painel fica salva.

Abas: **Resumo, Arquivo, Câmera, Exposição, Lente, GPS, IPTC/XMP e Todos**. Use as setas da barra de abas para alcançar as demais quando o painel estiver estreito. A busca filtra nomes de campos e valores. Os valores podem ser selecionados; informações longas também aparecem ao passar o mouse.

O painel acompanha a foto ativa nos três modos e em tela cheia, inclusive quando houver seleção múltipla. A aba **Todos** preserva os nomes técnicos e grupos dos campos disponíveis, incluindo dados específicos de fabricantes quando reconhecidos. Campos ausentes são indicados sem inventar valores. A leitura usa o ExifTool 13.67 incluído na distribuição; não requer instalação separada, não envia dados à internet e não altera as fotos. Se ele falhar, o Resumo informa a leitura parcial de EXIF por Pillow. Dados binários são representados por tamanho, sem despejar o conteúdo no painel.

## Imagens e RAW

Suporte de leitura por Pillow/pillow-heif e LibRaw/rawpy: JPEG, PNG, TIFF, BMP, WebP, HEIC/HEIF e RAW reconhecidos pelo LibRaw, com extensões ARW, CR2, CR3, DNG, NEF, NRW, ORF, PEF, RAF, RAW, RW2 e SRW.

RAW usa prévia embutida quando disponível e decodificação como alternativa. A visualização individual identifica a prévia; a imagem exibida é limitada a 2560 pixels no maior lado. Esta versão não oferece inspeção de foco a 100% da resolução original. Suporte por câmera exige teste com amostras reais. Foram testados formatos raster e um DNG sintético, além de orientação e falhas de decodificação. Não há garantia de suporte a toda câmera/variante RAW.

Perfis ICC embutidos são convertidos para sRGB quando válidos; não há prova de impressão com ICC nem gestão completa do perfil do monitor. Não é um revelador RAW ou editor de imagem.

## Dados locais

Marcações e fotos removidas do catálogo: `%LOCALAPPDATA%\EasyPhotoPicker\annotations.sqlite3`.
Cache de miniaturas: `%LOCALAPPDATA%\EasyPhotoPicker\thumbnails`.
Preferências: `settings.json` na mesma pasta. Erros inesperados: `errors.log`.

Nenhuma foto é enviada à internet. Marcações não alteram os arquivos originais. Elas são associadas ao caminho absoluto; mover fotos por fora do aplicativo não migra as marcações automaticamente. Ainda não há exportação XMP/integração com Lightroom. Arquivos auxiliares XMP e pares RAW+JPEG são tratados separadamente; o app transfere ou exclui apenas os arquivos de imagem selecionados.

## Desenvolvimento

Windows, Python 3.14, PySide6/Qt, SQLite, Pillow, rawpy/LibRaw, pillow-heif, pywin32 e ExifTool 13.67. Código: `app.py` (interface/tarefas), `backend.py` (catálogo/leitura), `fileops.py` (operações de arquivos), `metadata_panel.py` (painel) e `metadata_reader.py` (extração de metadados). Para compilar, manter a distribuição ExifTool em `vendor/exiftool`; origem e licenças em `vendor/README.md` e no pacote original.

```powershell
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements.txt
.venv/Scripts/python scripts/setup_exiftool.py
.venv/Scripts/python app.py
.venv/Scripts/python -m unittest discover -v
.venv/Scripts/python -m pip install pyinstaller==6.22.3
.\Build.cmd
```

O script `scripts/setup_exiftool.py` baixa a versão fixada do ExifTool e verifica seu SHA-256 antes de extrair. A distribuição de terceiros não é versionada no Git. O workflow de Windows executa os testes e gera o ZIP; ao enviar uma tag `v*`, publica o pacote em uma Release. Nenhuma foto, catálogo pessoal, cache, ambiente virtual ou arquivo de teste local é publicado.

Para uma sessão isolada de teste: `app.py CAMINHO_DA_PASTA --data-dir CAMINHO_DOS_DADOS`. Os testes de interface rodam com Qt offscreen e usam arquivos temporários; testes de exclusão cancelam a confirmação ou simulam falhas. Qualquer teste real da Lixeira utiliza somente arquivos temporários criados para esse fim.
