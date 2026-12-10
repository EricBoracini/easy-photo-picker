# Validação — 09/12/2026

30 testes automatizados aprovados (`.venv/Scripts/python -m unittest discover -v`).

Cobertura: persistência e remoção do catálogo; combinação de filtros; orientação JPEG/TIFF/HEIC; raster transparente e ICC; RAW por DNG sintético e prévia simulada; arquivos corrompidos; seleção em lote e marcação por teclado; troca de visualização; tela cheia em grade/lista/individual; fundo branco; cancelamento da confirmação de exclusão; transferência em segundo plano; conflitos de nomes, cópia parcial, falha de sincronização e falha de remoção da origem; marcas e visibilidade do destino; veto COM contra exclusão não reciclável.

Regressões verificadas: limpar os alvos de ação imediatamente ao trocar de pasta, manter a foto individual dentro da seleção que será organizada e não reportar sucesso como cancelamento ao fechar a janela de progresso.

Teste real da Lixeira em thread de trabalho com arquivos descartáveis criados para o teste: conteúdo confirmado no item reciclado; veto COM provocado manteve o arquivo original. Nenhuma foto pessoal foi usada nessas operações.

Revisão visual na janela Windows: grade, visualização individual, filmstrip, tela cheia, saída por Esc, fundo branco e menu de organização. Dados de teste isolados em `test-artifacts`; imagens de demonstração copiadas dos papéis de parede do Windows.

Executável PyInstaller final aberto e inspecionado com JPEG e DNG sintético; ambos renderizaram na grade e no filmstrip. Confirmada a inclusão dos componentes de RAW e das dependências nativas da interface. As três regressões de interface foram verificadas também por uma segunda revisão independente, sem reprodução após as correções.

Limites: sem amostras RAW reais das câmeras de Eric; sem benchmark de pasta grande; sem validação de cor por instrumento/perfil de monitor. RAW usa prévias quando disponíveis e visualização limitada a 2560 px. Esta primeira versão precisa de uso prático para refinar compatibilidade e desempenho.

## 10/12/2026 — metadados e fundo cinza

39 testes aprovados. Novos testes cobrem o painel acompanhando a foto, abrir/fechar, limpar ao retirar a seleção, ignorar um resultado antigo após trocar de foto, alternar preto/cinza/branco e salvar a preferência. ExifTool 13.67 leu JPEG/TIFF/DNG com nomes Unicode e dados EXIF/GPS sem alterar conteúdo ou data dos arquivos. Casos sem ferramenta, executável inválido, timeout, saída inválida e imagem corrompida apresentam fallback/aviso. MakerNotes proprietárias de câmeras reais continuam sem fixture específica.

Executável atualizado aberto e inspecionado: painel mostrou 31 campos do DNG sintético e identificou a fonte ExifTool, confirmando a ferramenta incluída no pacote. Revisão visual confirmou painel aberto/recolhido, abas com setas de rolagem e fundo cinza na visualização individual. O atalho existente aponta para a versão atualizada.

## v0.1.1 — Windows paths

40 testes locais aprovados. Um teste de regressão verifica que caminhos Windows 8.3 e longos compartilham marcações e estado de remoção do catálogo. A normalização corrige divergências reveladas pelo runner Windows do GitHub, cujo diretório temporário utiliza um caminho abreviado.
