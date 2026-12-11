#!/usr/bin/env bash
set -euo pipefail

case "${1:-}" in
  -h|--help)
    printf '%s\n' \
      "Usage: $0 [output-directory]" \
      "Build the paper and export each figure and table as a standalone PDF." \
      "Recompute and verify the result tables from the archived benchmark data." \
      "Requires Python 3 and a TeX installation with ACM class dependencies." \
      "Set PAPER_TEX_ROOT to use an alternate workspace TeX installation." \
      "Default output directory: build/paper-figures"
    exit 0
    ;;
esac
if [[ $# -gt 1 ]]; then
  printf 'Usage: %s [output-directory]\n' "$0" >&2
  exit 2
fi

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
paper="$root/paper/acmart-primary"
output="${1:-$root/build/paper-figures}"
mkdir -p "$output"
output="$(cd "$output" && pwd)"

for tool in python3 pdflatex bibtex; do
  if ! command -v "$tool" >/dev/null; then
    printf 'Required executable not found: %s\n' "$tool" >&2
    exit 1
  fi
done

# Use the normal TeX search paths or the workspace's local BasicTeX additions.
tex_root="${PAPER_TEX_ROOT:-}"
local_tex="$root/build/pass-ablation-integrated/tex"
if [[ -z "$tex_root" && -z "${TEXMFHOME:-}" && -d "$local_tex/texmf" ]]; then
  tex_root="$local_tex"
fi
if [[ -n "$tex_root" ]]; then
  tex_root="$(cd "$tex_root" && pwd)"
  export TEXMFHOME="$tex_root/texmf"
  export TEXMFVAR="$tex_root/texmf-var"
  export TEXMFCONFIG="$tex_root/texmf-config"
  export TEXINPUTS="$TEXMFHOME/texmf-dist/tex//:${TEXINPUTS:-}"
fi
export BIBINPUTS="$paper:${BIBINPUTS:-}"
export BSTINPUTS="$paper:${BSTINPUTS:-}"

work="$(mktemp -d "$output/.build.XXXXXX")"
trap 'if [[ $? -eq 0 ]]; then rm -rf -- "$work"; else printf "Build details: %s\n" "$work" >&2; fi' EXIT

python3 - "$root" "$work" <<'PY'
import csv
import json
import re
import sys
from decimal import Decimal
from pathlib import Path

root, work = map(Path, sys.argv[1:])
source = (root / 'paper/acmart-primary/report.tex').read_text()
preamble, _, report = source.partition(r'\begin{document}')
float_pattern = re.compile(
    r'^[ \t]*\\begin\{((?:figure|table)\*?)\}(?:\[[^\n]*\])?[ \t]*\n'
    r'(.*?)^[ \t]*\\end\{\1\}',
    re.MULTILINE | re.DOTALL,
)
wrapper = r'''
\begin{document}
% The sigconf manuscript switches to two columns at \maketitle.
\twocolumn
\setcounter{@kind@}{@previous@}
\newsavebox{\artifactbox}
\sbox{\artifactbox}{%
  \begin{minipage}{@width@}
    \captionsetup{type=@kind@}
    @body@
  \end{minipage}%
}
\pdfhorigin=0pt
\pdfvorigin=0pt
\pdfpagewidth=\dimexpr\wd\artifactbox+12pt\relax
\pdfpageheight=\dimexpr\ht\artifactbox+\dp\artifactbox+12pt\relax
\shipout\vbox{\kern6pt\hbox{\kern6pt\usebox{\artifactbox}\kern6pt}\kern6pt}
% The only page has been shipped. Skip the ACM end-of-document page hooks.
\csname @@end\endcsname
'''

tables = {}
counts = {'figure': 0, 'table': 0}
for environment, body in float_pattern.findall(report):
    kind = environment.rstrip('*')
    counts[kind] += 1
    number = counts[kind]
    if kind == 'table':
        label = re.search(r'\\label\{([^}]+)\}', body)[1]
        tables[label] = (number, body)
    tex = wrapper.replace('@kind@', kind).replace('@previous@', str(number - 1))
    width = r'\textwidth' if environment.endswith('*') else r'\columnwidth'
    (work / f'{kind}-{number}.tex').write_text(
        preamble + tex.replace('@width@', width).replace('@body@', body)
    )
if not all(counts.values()):
    raise SystemExit('Expected figures and tables in report.tex.')


def write_verified_table(label, header, rows):
    number, body = tables[label]
    for name, *values in rows:
        line, = (line for line in body.splitlines()
                 if line.lstrip().startswith(f'{name} &'))
        formatted = line.split('&', 1)[1].replace('{,}', ',').replace(',', '')
        displayed = re.findall(r'-?\d+(?:\.\d+)?', formatted)
        if displayed != [str(value) for value in values]:
            raise SystemExit(
                f'Table {number}, {name}: report has {displayed}; '
                f'archived measurements give {values}.'
            )
    with (work / f'table-{number}.csv').open('w', newline='') as output:
        writer = csv.writer(output)
        writer.writerow(header)
        writer.writerows(rows)


def archive(path):
    return {entry['benchmark']: entry
            for entry in json.loads((root / 'reports' / path).read_text())}


keys = ('rows', 'columns_including_one', 'nnz_total')
integrated = archive('integrated-row-search/results.json')
native = archive('circom-o2-comparison/results.json')
paired = [entry for entry in integrated.values()
          if entry['before']['status'] == entry['after']['status'] == 'success']

aggregate = []
for label, key in zip(('Rows', 'Columns', 'Nonzeros'), keys):
    before, after = (sum(entry[mode]['metrics'][key] for entry in paired)
                     for mode in ('before', 'after'))
    reduction = Decimal(100) * (before - after) / before
    aggregate.append((label, before, after, f'{reduction:.2f}'))
write_verified_table('tab:integrated-search-totals',
                     ('metric', 'search_off', 'search_on', 'reduction_percent'),
                     aggregate)

circuits = {
    'Matrix power': 'libs/circomlib-matrix/test/circuits/matPow_test.circom',
    'Window4': 'applications/Window4/src/main.circom',
    'Average pooling with stride': 'libs/circomlib-ml/test/circuits/AveragePooling2D_stride_test.circom',
    'ReLU': 'libs/circomlib-ml/test/circuits/ReLU_test.circom',
}
selected = []
for name, benchmark in circuits.items():
    llzk = integrated[benchmark]
    circom = native[benchmark]
    if llzk['source_sha256'] != circom['frontend']['sha256']:
        raise SystemExit(f'Archived inputs do not match for {benchmark}.')
    runs = (llzk['before'], llzk['after'], circom['circom_o2'])
    if any(run['status'] != 'success' for run in runs):
        raise SystemExit(f'Missing a successful compilation for {benchmark}.')
    before, after, o2 = (run['metrics'] for run in runs)
    selected.append((name, *(mode[key] for key in keys for mode in (before, after)),
                     *(o2[key] for key in keys)))
write_verified_table(
    'tab:integrated-search-examples',
    ('circuit', *(f'llzk_{key}_{mode}' for key in keys for mode in ('off', 'on')),
     *(f'circom_o2_{key}' for key in keys)),
    selected,
)
PY

run_tex() (
  cd "$paper"
  pdflatex -interaction=nonstopmode -halt-on-error -output-directory="$work" "$1"
)

run_tex report.tex >"$work/report-build.log"
(cd "$work" && bibtex report) >"$work/bibtex.log"
run_tex report.tex >>"$work/report-build.log"
run_tex report.tex >>"$work/report-build.log"
if grep -Eq 'undefined references|undefined citations|Citation .* undefined|Reference .* undefined' "$work/report.log"; then
  printf 'The report contains unresolved references.\n' >&2
  exit 1
fi

for tex in "$work"/figure-*.tex "$work"/table-*.tex; do
  run_tex "$tex" >"${tex%.tex}-build.log"
done

cp "$work"/report.pdf "$work"/figure-*.pdf "$work"/table-*.pdf "$work"/table-*.csv "$output/"
printf 'Wrote the report, figure PDFs, and table PDFs and CSVs to %s\n' "$output"
