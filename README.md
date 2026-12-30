# Discovery II Td5 diagnostics

A Python 3 project for reading engine and suspension data from a Land Rover
Discovery II Td5. Live engine reading over a USB KKL cable works on the car. The
ELM327 Bluetooth adapter tested with this project did not work with the ECU.

Start with the [dashboard](#dashboard-local). The CLI decodes captured coolant-temperature responses and checks Bluetooth
communication with an ELM adapter. Offline decoding uses the standard library.

```sh
python3 td5.py '12 61 1A 0B 61 0B AF 0B 3F 0C 50 0B 2C 0C C0 0B 39 0C 72 1E'
python3 -B -m unittest -v
```

The example prints `Coolant temperature: 18.1 °C`. The frame comes from a
[vehicle capture published by TD5-Dash](https://github.com/JRogers83/TD5-Dash/blob/main/documentation/TD5-ECU-Confirmed-Protocol.md#12-complete-working-session-trace).

## Bluetooth on macOS

Plug the adapter into the Discovery and switch the ignition on with the engine
off. Install the Bluetooth dependencies in a virtual environment.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-bluetooth.txt
```

For BLE, allow Bluetooth access if macOS prompts, then scan and use the ID
printed beside the adapter. The scan can also show unrelated nearby devices.

```sh
python td5.py --scan ble
python td5.py --connect "DEVICE-ID"
```

For Bluetooth Classic, pair the adapter in macOS Bluetooth settings first.
List serial callout ports and use the path macOS exposes for the adapter.
The list can also include USB serial ports.

```sh
python td5.py --scan classic
python td5.py --connect /dev/cu.OBDII
```

Replace the example path with the one from the scan. Set `--baud` if your
serial adapter requires a speed other than the default 38400. BLE connection
supports the FFF2/FFF1, FFE1, and Nordic UART characteristic layouts.

The connection check sends `ATI`, prints the adapter identification, and
disconnects. The ELM327 tested on the car could not exchange Td5 frames, so live
readings use an FT232RL USB KKL cable instead. The Bluetooth commands stay for
testing other adapters.

[Implementation plan](docs/superpowers/plans/2026-11-23-td5-diagnostics.md)

## Probe the Td5 ECU over BLE

With the Discovery parked, ignition on, and engine off, run:

```sh
python td5.py --probe-td5 "DEVICE-ID"
```

Use the ID reported by the BLE scan if it differs. The probe logs each adapter
reply and asks the adapter to close the protocol when finished. If the adapter
rejects `AT FI` with `?`, the probe verifies protocol 5 with `AT DPN` before
sending `81` to trigger automatic fast init. It requires a checksum-valid Td5
StartCommunication frame to report
success. If the adapter only reports `OK`, filters the frame, or rejects an AT
command, share the transcript. A missing frame leaves compatibility unresolved.

The probe starts communication only. It does not clear faults, change ECU
settings, or read coolant yet.

To try the experimental 5-baud wake-up at address 0x81 with the same dongle:

```sh
python td5.py --probe-td5-slow "DEVICE-ID"
```

This tries protocol 4 and logs the result of `AT SI`. If the adapter reports
a successful initialization, the probe also asks for the keyword bytes with
`AT KW`. Keywords can indicate progress even when the probe cannot confirm a
Td5 StartCommunication frame.

For dongles that need the tester address set separately from the request
header, add `--td5-tester-f7` to the fast probe. It sends `AT TA F7` before
setting the Td5 request header and prints the adapter's reply.

## Probe the Td5 ECU over USB

Use an FT232RL-based KKL cable with a K-line transceiver connected to OBD
pin 7. On macOS, install libusb and the optional Python dependency:

```sh
brew install libusb
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-usb.txt
```

1. Plug the cable into USB and run `python td5.py --scan-usb` to list matching
   FTDI interfaces. This only checks USB detection.
2. Park the Discovery, turn the ignition off, disconnect the ELM327 and plug
   the KKL cable into the OBD socket. Connect USB, then turn the ignition to
   position II with the engine off.
3. Run `python td5.py --probe-usb`. If more than one FT232R is connected, pass
   the quoted URL printed by the scan as the argument to `--probe-usb`.

The probe generates the wake-up pulse, switches to 10,400 baud, handles cable
echo, and prints the StartCommunication and StopCommunication frames.
A successful handshake prints the ECU's keyword bytes. This is the connection
milestone. The dashboard opens the diagnostic session and reads the live values.

[PyFtdi installation](https://eblot.github.io/pyftdi/installation.html) ·
[Td5 reference trace](https://github.com/JRogers83/TD5-Dash/blob/main/documentation/TD5-ECU-Confirmed-Protocol.md#12-complete-working-session-trace)

## SLS rear suspension

`python td5.py --sls-supply LEFT_V RIGHT_V` checks recorded height-sensor supply
voltages offline.

`python td5_slabs.py 'ftdi://ftdi:232:SERIAL/1'` reads the SLABS through the USB
KKL cable with the vehicle parked and the ignition on. It reads stored and
current faults, height-sensor supply and heights, the door input, the voltages
seen by the module and the raw settings blocks, and saves the result as JSON.
`--watch`, `--door-samples` and `--engine-samples` repeat readings over time.
`--abs-inputs` adds the gear switches, wheel speeds, brake input and wheel sensor
voltages, and `--identity` adds the software versions and the VIN stored in the
module. These two come from published evidence and are not yet checked on the
car.
The compressor and raise routines are active commands, sent only with
`--compressor-test` and `--raise-pulses`. See the
[SLS diagnostic notes](docs/sls.md) for what was confirmed on the car and what
is still unknown.

`python3 td5_height.py` shows the live heights (`live`), converts them to
millimetres (`calibrate`) and raises or lowers the rear to a set height (`set`).
`set` moves the car, needs `--yes` and has only run in simulation so far. Try it
without the car: `python3 td5_height.py set --mm 480 --simulate normal`.

`python3 td5_clear_slabs_faults.py --yes` erases the SLABS fault memory. It reads
the faults before and after, saves both readings and stops without erasing when a
reading fails or a wheel is turning. The request (`14 FF FF`, reply `54`) was
published from another Discovery 2 and has not been tried on this car. Use
`--simulate` to see the steps without the cable.

## Dashboard local

```sh
python3 dashboard.py
```

Abrir [http://127.0.0.1:8765](http://127.0.0.1:8765) no Mac ou no navegador
do próprio Raspberry Pi. O modo de demonstração funciona sem carro nem
dependências adicionais. Com `requirements-usb.txt` e libusb instalados,
«Testar ligação USB» tenta estabelecer e terminar uma sessão com o motor.

«Gravar demonstração» regista amostras simuladas enquanto a página está aberta.
«Registar observação SLS» guarda as tensões introduzidas e o estado observado
da luz. O CSV inclui origem, data/hora UTC e alarmes. «Descarregar CSV» exporta
todos os registos. Para guardar noutro ficheiro, usar `--log caminho.csv`.

A app mostra apenas alarmes derivados dos dados disponíveis. As leituras do
motor apresentadas na demonstração são simuladas.

Durante a monitorização por USB, um alerta ativo aparece numa faixa vermelha no
topo da página e toca um som, enquanto a página estiver aberta. Os limites por
omissão são 105 °C, 12,0 V, 13,0 V com o motor a trabalhar e 1,3 bar de turbo.
São valores de partida, editáveis em «Configuração». Um campo vazio desativa o
alerta. Limites vazios guardados numa versão anterior recebem estes valores.

No «Painel», em «Motor» e em «Ar e combustível», cada leitura tem um gauge. A
zona vermelha começa na red line e a amarela mostra que o valor está perto.
Dentro da red line, o cartão fica vermelho e indica o limite. Refrigeração,
bateria e turbo usam os limites dos alertas, e o MAP usa o limite do turbo mais
a pressão atmosférica. A rotação usa 4850 rpm, a rotação máxima regulada no
manual de oficina. Os 80 °C da admissão e os 90 °C do combustível são
estimativas do projeto. Estes três valores mudam-se em «Configuração» e não
tocam o alerta. As leituras sem limite conhecido têm gauge sem zona vermelha.

Se uma resposta do motor se perder, o pedido é repetido. Se a ligação cair, a
app volta a ligar ao fim de 2, 5, 10 e depois 15 segundos, até carregares em
«Terminar monitorização». A gravação continua no mesmo CSV, com uma falha nas
horas em que não houve leituras. O comportamento foi testado com respostas
simuladas e falta confirmá-lo no carro. A última resposta em falta ou não
reconhecida de cada bloco fica no relatório de «Diagnóstico», em `pid_problems`.

No separador «Alarmes», cada falha do motor aparece com o nome em português e o
estado, por exemplo «04-1 · Circuito do sensor de temperatura do ar de admissão ·
sinal alto registado». A tabela em `web/app.js` cobre as 211 posições com nome
conhecido e é uma tradução da tabela publicada em
github.com/openostler/ostler-pack-lr-d2, com licença CC BY-SA 4.0. Três nomes
estão por confirmar na origem (12-7, 14-7 e 21-8). As outras 69 posições não têm
definição pública e aparecem como «Sem definição». As falhas indicadas em
«Falhas do motor esperadas» aparecem como esperadas neste carro.

Para apagar a memória de falhas do motor, com a ignição ligada e o motor parado:
`python3 td5_clear_faults.py --yes`. O comando lê as falhas, envia o pedido de
limpeza (`31 DD` com 18 bytes a zero, resposta `02 71 DD 50`, confirmado no
carro a 23/12/2026), volta a ler e guarda as duas leituras em
`td5-falhas-limpeza-AAAAMMDD-HHMMSS.json`. O dashboard nunca envia este pedido nem
o de limpeza do SLABS.

No separador «Suspensão», «Ler SLABS por USB» abre uma sessão só de leitura com
o SLABS, com o carro parado e a ignição ligada. Mostra as falhas registadas e
atuais, a alimentação e as contagens dos sensores de altura, o estado das
portas, as tensões vistas pelo módulo e os blocos de definições em bruto.
«Exportar leitura» guarda o resultado em JSON. Cada leitura feita no dashboard fica
guardada e «Histórico das leituras do SLABS» mostra as falhas que apareceram e as
que saíram. Só dois bits de falha têm texto
público. A escala da tensão dos sensores e o significado dos blocos de
definições estão por confirmar.

A mesma leitura preenche, em «ABS e HDC», os interruptores de neutro,
marcha-atrás, reduzidas e bloqueio do diferencial, a velocidade e a tensão dos
sensores das rodas e o valor do travão, e mostra o VIN e o software guardados
no SLABS. A identificação do motor inclui a referência da centralina e a
monitorização inclui a posição do acelerador. Estas leituras vêm da evidência
publicada e ainda não foram verificadas no carro.

O dashboard tem cinco áreas: «Condução», «Viagens», «Suspensão», «Avarias» e
«Configuração». Cada área tem os seus separadores e mostra só leituras que a app
sabe fazer. Caixa automática, ACE, carroçaria e airbags não têm separador.

O separador «Ar e combustível» inclui MAF, MAP, pressão atmosférica, pressão do
turbo, temperatura da admissão e quantidade de injeção. Na demonstração,
L/h e L/100 km são calculados a partir de dados simulados, com uma densidade de
gasóleo assumida de 0,835 kg/L. A média inclui o combustível estimado ao
ralenti e reinicia ao iniciar outra demonstração. A leitura da ECU funciona no
carro. O consumo é uma estimativa a partir da injeção e precisa dos
abastecimentos para ser corrigido.

O gráfico do «Painel» mostra os últimos 2, 5 ou 15 minutos, com eixo de tempo. A
«Vista de condução», em `/conducao`, mostra velocidade, refrigeração, turbo e
consumo em tamanho grande para um ecrã pequeno. Um valor com mais de 10 segundos
passa a «—».

Em «Configuração», guarda o URL FTDI da interface. Por omissão, a configuração
fica em `td5-registos.config.json`, junto do CSV. Usa `--config` para indicar
outro ficheiro. Em «Diagnóstico», testa a ligação USB, consulta as tramas e
exporta o último resultado para JSON. Também podes descodificar uma captura
hexadecimal de temperatura sem ligar o carro.

«Configuração» também guarda o perfil do Discovery, cartões, unidades, tema,
gráfico inicial, campos do CSV e limites dos alertas locais. Os limites são
introduzidos em °C, V e bar. A exportação conserva as unidades de origem.
Em «Abastecimentos e serviços», podes guardar notas de manutenção no CSV. Em
«Viagens», na demonstração, podes iniciar ou terminar uma viagem simulada.

Durante a monitorização USB, a app guarda cada viagem sozinha: distância,
duração, velocidade média e máxima, gasóleo estimado e tempo ao ralenti. A
viagem começa com o motor a trabalhar e continua se a ligação voltar em menos
de 10 minutos. Falhas de leitura até 60 segundos são preenchidas com a média
das velocidades antes e depois. Nas mais longas, a distância não é contada e a
viagem indica o tempo sem dados. Viagens com menos de 100 metros não ficam no
histórico. A distância vem da velocidade em km/h inteiros da centralina e ainda
não foi comparada com o conta-quilómetros do carro.

O conta-quilómetros não tem leitura pública. Em «Quilómetros totais», introduz
o valor do quadrante uma vez e a app soma os quilómetros registados. Os que
fizeres sem a app faltam no total, por isso acerta-o quando for preciso. Apagar
uma viagem não altera o total. Tudo fica em `td5-registos.viagens.db`, ao lado
do CSV e fora do git. Para uma cópia de segurança, copia esse ficheiro com o
dashboard parado.

Em «Abastecimentos», regista os litros e os quilómetros do quadrante. Entre dois
depósitos cheios, a app compara o consumo real com o estimado e corrige o consumo
mostrado. Usa as três comparações mais recentes e só as que têm pelo menos 100 km,
com 80% a 115% dos quilómetros registados pela app. Um abastecimento também acerta
os quilómetros totais. O CSV e a base de dados guardam sempre a estimativa
original, e o CSV das viagens tem as duas.

Em «Serviços por quilómetros», define os teus intervalos. A app avisa no «Painel» e
na vista de condução quando faltarem 500 km. Abastecimentos, serviços e leituras do
SLABS ficam no mesmo ficheiro das viagens. Estes limites são escolhas do projeto.

O separador «Centralinas» permite preparar e exportar rascunhos locais para
motor, SLABS, BCU, quadrante e SRS. Inclui também o inventário de leitura e
operações de oficina da caixa e do ACE. Os rascunhos são guardados no mesmo
ficheiro JSON das preferências. A UI identifica o VIN da BCU, o VIN do SRS
e o VIN no histórico de programação da ECU Td5 NNN como fontes documentadas.
A leitura direta desses valores e a aplicação de rascunhos ao veículo ainda
não estão disponíveis.

## Comparação de mapas Td5

Em «Mapas Td5», seleciona uma referência de fábrica e um mapa encontrado,
ambos com o mesmo formato e tamanho. A comparação é local no navegador e
mostra SHA-256, posição e extensão das diferenças e, no tamanho Nanocom
documentado, diferenças antes e a partir do bloco de combustível. O
relatório JSON inclui os primeiros 200 intervalos e a contagem total.
Uma extensão e um tamanho reconhecidos não comprovam a variante nem
interpretam as tabelas de calibração.

A extração direta da ECU pelo Gutol está pendente. Para uma ECU NNN, podes
importar uma exportação obtida com uma ferramenta Td5 compatível.

[Formato Nanocom e posição do bloco de combustível](https://www.discotd5.com/node/30)

A monitorização USB pode gravar amostras reais para CSV e aplicar os limites
de alerta do painel às leituras disponíveis. As leituras avançadas do motor
são consultadas por rotação de grupos, pelo que cada grupo é atualizado com
menos frequência do que o líquido de refrigeração. Os grupos dependem das
respostas da versão da ECU. BCU, ACE, caixa automática e SRS continuam
a precisar de validação separada dos respetivos protocolos.

## Licences and credits

The project's own code is under the [MIT licence](LICENSE). Two parts keep their
own terms: the Portuguese fault table and the SLABS vehicle data (CC BY-SA 4.0),
and the algorithm for the ECU key (BSD 2-Clause). See
[third-party material](THIRD_PARTY_LICENSES.md) for credits and licences.
