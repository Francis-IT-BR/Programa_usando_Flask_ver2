# Programa criado por: Márcio Francisley M. dos Santos
# Planilhas Web e Gráficos — Investimentos e Gastos Públicos
Aplicação web em Python (Flask) para consulta, filtragem, consolidação e visualização gráfica de dados de investimentos, gastos públicos e indicadores fiscais/macroeconômicos para o eixo **SP**, **MG** e **RJ**, com formatação numérica no padrão brasileiro (`pt-BR`).

O programa coleta dados online em tempo real a partir de APIs públicas de servidores/bases governamentais para realizar formatações e filtros que exibem em página web os dados financeiros dos governos no eixo industrial e econômico (**São Paulo**, **Minas Gerais** e **Rio de Janeiro**). Os dados ficam disponíveis para consulta ao utilizar o programa, permitindo filtros de ano, estado e categoria(s), bem como a visualização de todos os dados sem filtros.

> **Observações importantes:**
> - Conforme a origem ou o formato bruto obtido, valores numéricos podem chegar com ponto decimal ou com separadores de milhar (incluindo vírgula em determinados formatos/fontes), e a aplicação realiza a conversão para o padrão numérico/monetário brasileiro (`pt-BR`, com ponto para milhares e vírgula para decimais).
> - O programa também permite a visualização dos dados planificados em gráficos, com e sem filtros, conforme as definições do usuário na interface.
> - **Sistema operacional testado:** o software foi desenvolvido e testado em **Windows** (Windows 11) e **não foi testado nem executado em Linux ou macOS**.

## Visão Geral do Programa

O projeto reúne uma camada de processamento de dados em Python e uma interface web interativa em HTML/Jinja2, CSS e JavaScript:

- **Coleta, processamento e rotas (Python / Flask):** consulta as fontes de dados via API, aplica filtros por UF e exercício/ano, calcula totais, médias e tabelas consolidadas, e envia os dados estruturados para o template.
- **Interface e planilhas web (`templates/index.html`):** renderiza as tabelas no navegador com busca, paginação por lotes ("Ver mais" / "Mostrar menos"), seleção de tipos de gráfico (barras e pizza via `Chart.js`) e alternância entre temas visuais.
- **Manipulação tabular (`pandas`):** utilizada na preparação e organização de tabelas, agrupamentos, filtros e consolidações antes da renderização.

## Estrutura das Planilhas e Visualizações

- **Barra superior:** exibe aviso sobre a posição dos gráficos abaixo de cada planilha, orientação para uso dos filtros de UF, ano e categorias, e botão de alternância de tema.

### Componentes Visuais na Aplicação com Flask

- **Planilha Estilo Excel — Investimentos (UF, Ano e Categoria):** lista células com referência de coluna/linha (`A`–`D`), estado, ano, categoria de investimento, valor em R$ bilhões e totalizador.
- **Planilha Web — Investimentos por Categoria e Estado:** permite filtrar por faixa em relação à média, item de investimento e termo de busca, exibindo média e soma.
- **Planilha Web — Gastos Públicos por Categoria e Estado:** permite filtrar categorias por caixa de combinação com chips, busca textual e quantidade de linhas por página, com totalizador dinâmico.
- **Planilha Web — Consolidado de Gastos por Categoria e Estado:** consolida valores por UF e `TOTAL_EIXO (R$ bi)`, recalculando os totais conforme o filtro aplicado na busca.
- **Planilha Web — Painel Anual Fiscal e Macroeconômico:** apresenta indicadores anuais por UF e ano com totalizadores por coluna.

## Formatos Numéricos Originais nas Fontes Acessadas via API

Esta seção registra o padrão esperado e os pontos de conferência dos valores numéricos retornados diretamente pelas APIs consultadas, antes da formatação visual no padrão brasileiro (`pt-BR`).

### 1. Padrão Esperado em Respostas JSON de APIs

- **Separador decimal:** ponto (`.`) nos campos numéricos brutos (ex.: `7.06`, `124.58`), tanto em tipos numéricos (`number`, `float`, `int`) quanto em campos textuais numéricos padronizados.
- **Separadores de milhares, milhões e bilhões:** em respostas JSON estruturadas, os valores brutos geralmente não trazem separador de milhar (ex.: `3963.51`), embora determinados retornos ou formatos possam apresentar separadores como vírgula (`,`) ou ponto (`.`). O agrupamento de milhares com ponto (`.`) e decimais com vírgula (`,`) é aplicado na formatação `pt-BR` do `templates/index.html`.

### 2. Cuidados Considerados Durante o Desenvolvimento do Programa

1. **Inspecionar o payload bruto da API:** registrar um exemplo real da resposta de cada endpoint antes da formatação `pt-BR`.
2. **Confirmar tipo e separador decimal:** anotar se o campo chega como número ou string e se o decimal original usa ponto (`.`) ou vírgula (`,`).
3. **Confirmar separadores de milhar:** registrar se milhares, milhões e bilhões vêm sem separador no dado bruto ou se há agrupamento por `.` ou `,`.
4. **Confirmar unidade e escala original:** documentar a escala original da fonte e a conversão/formatação aplicada no programa.
5. **Validação prévia em terminal:** foram feitos testes com saída em tela no terminal do VS Code antes da criação da aplicação web com Flask.

# 3 Requisitos de instalação. Versão do Python: Python 3.14.7
``` Instalar o Git, outras bibliotecas Python: flask, pandas, requests
Arquivo principal: version4_dados_publicos_investimentos_e_ppp.py e arquivo de código Flask para executar o programa: flask2_pt_br_categorias_de_investimentos_gastos_ppp_2026.py
Programa executado e testado via VSCode e Prompt de Comandos do Windows 11, incluindo preparação, instalações e execução```
# Pastas importantes:
- Ambiente: .venv
- Pasta do arquivo que renderiza e exibe a aplicação (Front End): templates
- Arquivo HTML que a aplicação Flask executa para exibir os dados e Front End: index.html
- Programa_usando_Flask_ver2 (adicionada ao diretório local após clonar o repositório

## Como Usar a partir do GitHub (Windows 11)
- Versão do git: git version 2.56.1.windows.2
- Criar diretório novo e vazio, em seguida acessar o novo diretório:
``` mkdir teste-programa
cd teste-programa```

### 1. Clonar o Repositório

No PowerShell, CMD ou terminal do VS Code:

```powershell
git clone https://github.com/Francis-IT-BR/Programa_usando_Flask_ver2 .
```
### 2. Acessar o diretório novo criado após a clonagem do repositório. Nome do diretório: Programa_usando_Flask_ver2
- (Prompt de comandos do Windows 11 ou Terminal do VSCode)
```cd Programa_usando_Flask_ver2
```
### 3. Criar Ambiente Virtual e Instalar Dependências

Crie e ative o ambiente virtual `.venv` no Windows 11 (Prompt de comandos ou Terminal do VSCode)  e instale as dependências listadas em `requirements.txt`:

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

### 3. Executar a Aplicação Flask

Com o ambiente virtual ativado na pasta raiz do projeto, inicie o servidor Flask (ajuste `app.py` caso o arquivo principal tenha outro nome):

```powershell
python flask2_pt_br_categorias_de_investimentos_gastos_ppp_2026.py
```

# As saídas de dados coletados e pesquisas em terminal são adicionais para facilitação de leitura e conferências, mas o formato proposto está na página Web:
# Após iniciar o servidor, abra o endereço local exibido no terminal (geralmente `http://127.0.0.1:5000`) no navegador. Para encerrar a execução no terminal, pressione `Ctrl + C`.

# É importante saber critérios formais das bases de dados de origem, que são acessadas online para a exibição no programa em seu navegador:
O Arquivo adicional de nome "Pesquisas de dados públicos.pdf" detalha como estão os dados originais antes de processamentos e formatações feitas pelo programa.
No arquivo PDF acima também estão descritos o contexto das pesquisas e observações comparativas de dados com as justificativas.