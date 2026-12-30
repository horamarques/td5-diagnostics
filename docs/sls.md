# Diagnóstico SLS no Discovery II

A suspensão traseira autonivelante é gerida pelo módulo WABCO SLABS, que também
controla o ABS. O esquema Land Rover liga C0504-5 do SLABS ao pino 7 da ficha
OBD. O cabo USB KKL usa por isso o mesmo transporte físico, o que ficou
confirmado no carro.
A sessão do motor Td5 e a sessão SLABS devem ser tratadas separadamente.

## Disponível offline

```sh
python td5.py --sls-supply 5.02 4.55
```

Introduzir primeiro a tensão de alimentação do sensor de altura traseiro
esquerdo e depois a do direito, em volts, tal como aparece no diagnóstico.
Os números no exemplo são fictícios. A referência de 4,7 a 5,6 V é para a
alimentação dos sensores, não para o sinal de posição. Uma leitura fora do
intervalo identifica o circuito a investigar e não identifica a peça avariada.

## Leitura no carro

A leitura por USB foi validada no Discovery a 28/11/2026, sem ferramenta de
referência, com o cabo Gutol no pino 7:

```sh
python td5_slabs.py 'ftdi://ftdi:232:12345678/1'
```

O carro tem de estar parado e com a ignição ligada. O resultado fica num
ficheiro `td5-slabs-AAAAMMDD-HHMMSS.json` com as tramas trocadas. No dashboard,
«Ler SLABS por USB» faz a mesma leitura.

Os factos do protocolo vêm da evidência publicada em
[openostler/ostler-pack-lr-d2](https://github.com/openostler/ostler-pack-lr-d2),
`references/slabs`:

- Sessão: fast init no endereço 0x29 com `81 29 F7 81 22`, resposta `C1 57 8F`.
  Não precisa de sessão de diagnóstico nem de autenticação. O impulso tem de
  ser de 25 ms em baixo e 25 ms em cima.
- Cadência: cerca de uma trama por segundo. O módulo pode precisar de silêncio
  no barramento antes da inicialização.
- Falhas: `21 11` registadas e `21 47` atuais, 16 bytes com um bit por falha.
  Só os bits 3.4 e 10.4 têm texto público.
- Entradas SLS: `21 53` alimentação dos sensores (escala candidata de 0,024 V
  por contagem), `21 54` alturas esquerda e direita em contagens, `21 55` relé
  do compressor em bruto.
- Portas: `21 56`, byte 0, bit 0. Confirmado no carro com três portas.
- Tensões: `21 44`, bytes 12 e 13, bateria e alimentação do módulo a 1/16 V.
- Definições: `21 45`, `21 46`, `21 49` e `21 59` em bruto. O significado de
  cada bloco e a altura guardada não são conhecidos.
- Entradas ABS, por validar no carro: `21 42` interruptores (byte 0: bit 0
  neutro, bit 2 reduzidas, bit 3 marcha-atrás, bit 4 bloqueio do diferencial),
  `21 43` velocidade das quatro rodas em bruto, `21 48` travão em bruto e
  `21 50` tensão dos sensores das rodas a 0,02 V por contagem. A ordem das
  rodas não está confirmada.
- Identidade, por validar no carro: `1A 8B` versões de software e `1A 8D` VIN.
- Limpeza das falhas, por validar no carro: `14 FF FF`, resposta `54` cerca de 0,3 s
  depois. Só em `td5_clear_slabs_faults.py --yes`. Uma falha ainda presente volta.

Os comandos ativos só correm quando pedidos na linha de comandos, nunca pelo
dashboard: `--compressor-test` (`31 30 28`, cerca de 1 s de compressor) e
`--raise-pulses` (`31 33 28` e `31 34 28`). Com `--raise-read-every 10` os
impulsos de subida seguem encadeados. O módulo recusou o parâmetro `50` no
comando do compressor.

Os valores de posição são contagens do módulo. Dois lados com a mesma altura
física podem ter contagens diferentes.

### Observações de 28/11/2026

- As alturas leram 26 nos dois lados em 255 leituras, incluindo enquanto a
  traseira subiu 2 cm com a subida comandada. Os sensores não acompanharam a
  suspensão.
- Com o motor a trabalhar e as portas fechadas, o módulo não ligou o
  compressor em 2 min 40 s e não declarou falha.
- A subida comandada encadeada levantou a traseira. O ar não ficou: ouviu-se
  uma fuga no fole esquerdo.
- Falhas registadas: bytes 14 (bits 0 e 1) e 15 (bits 4 e 7), sem texto
  conhecido.

## Alturas ao vivo, calibração e altura pedida

No separador «Suspensão», «Ver alturas ao vivo» lê as duas alturas cerca de uma
vez por segundo até parar. Só envia pedidos de leitura. Usa a mesma ligação que
a monitorização do motor, por isso não funcionam em simultâneo. Na linha de
comandos: `python3 td5_height.py live`.

As contagens passam a milímetros depois de medir o carro, do centro de cada roda
ao bordo inferior do guarda-lamas. Com uma medição é usada a escala publicada,
cerca de 1,4 mm por contagem. Com duas, a pelo menos 10 contagens de distância,
a escala de cada lado é calculada. Uma leitura fora de 40 a 220, ou uma medição
que as contagens não acompanham, é recusada. A calibração fica em
`td5-altura-calibracao.json`, ao lado do CSV. É só da app e não altera a altura
guardada no SLABS.

```sh
python3 td5_height.py calibrate --left-mm 470 --right-mm 475
python3 td5_height.py set --mm 480 --simulate normal
python3 td5_height.py set --mm 480 --yes
```

`set` move o carro e só existe na linha de comandos. **Ainda só correu em
simulação.** Os comandos de descida (`31 35 28` e `31 36 28`) foram publicados a
partir de outro Discovery 2 e nunca foram enviados a este carro. `--simulate`
aceita `normal`, `stuck` (sensores presos) e `leak` (fuga) e não abre o cabo.

O comando recusa ou para quando:

- as leituras de altura estão fora da gama plausível, como o 26 de 28/11/2026;
- a leitura não muda depois de 16 impulsos de subida ou 5 de descida;
- a altura muda no sentido contrário ou passa muito do valor pedido;
- há uma porta aberta, uma roda não aparece parada ou falta uma leitura;
- o SLABS não confirma um comando;
- passam 180 s (`--time-limit`, até 600) ou é premido Ctrl+C.

O pedido tem de ficar entre 110 e 165 contagens. A roda parada lê 124 nos carros
publicados. Se este carro ler outro valor, o comando recusa e mostra-o. Estes
limites são escolhas do projeto e podem precisar de ajuste no carro.

A altura pedida é temporária. O SLABS mantém a sua própria altura-alvo e pode
voltar a nivelar o carro.

## Captura UART

Com o Discovery parado e uma ferramenta compatível a abrir exclusivamente o
módulo SLABS, usa um recetor K-line eletricamente só de receção ligado a uma
interface FTDI. Um cabo KKL normal só deve ser usado em paralelo se estiver
confirmado que o seu transmissor está isolado. A captura por software não
desativa o transmissor desse cabo.

```sh
python td5.py --listen-kline 'ftdi://ftdi:232:12345678/1' --listen-seconds 60 > slabs-rx.txt
```

Inicia a captura antes de abrir o módulo na ferramenta. Regista o diagnóstico
de falhas e as entradas SLS, guardando também os valores apresentados no ecrã.
A velocidade inicial de captura é 10400 baud, ajustável com `--listen-baud`.
Cada linha indica o tempo de receção de um bloco USB. Para medir impulsos de
inicialização e separar tramas pelo tempo entre bytes, usa uma captura de sinal
com um analisador lógico ligado à saída de um recetor K-line.

- [Biblioteca elétrica do Discovery II, secção ABS](https://landroverforums.com/forum/attachments/discovery-ii-18/electrical-diagram-exterior-lights-103872/discovery-ii-electrical-library-53936d1609996581)
- [Guia WABCO SLABS da Blackbox Solutions](https://www.blackbox-solutions.com/site/support/download?id=18)
