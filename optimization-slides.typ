#import "@preview/cetz:0.5.3"
#import "@preview/touying:0.8.0": config-common, config-info, config-page, themes
#import themes.simple: simple-theme, slide as touying-slide, title-slide

#show: simple-theme.with(
  aspect-ratio: "16-9",
  header: none,
  subslide-preamble: none,
  config-info(title: [Optimizing R1CS beyond LLZK and Circom]),
  config-page(
    width: 13.333in,
    height: 7.5in,
    margin: (x: 0.7in, y: 0.51in),
    fill: rgb("#F4F7FA"),
  ),
  config-common(breakable: false, detect-overflow: true),
)

#set par(leading: 0.55em)
#set smartquote(enabled: true)

#let teal = rgb("#00675F")
#let muted = rgb("#45566D")
#let pale = rgb("#E1EFED")
#let panel(body, fill: white) = block(width: 100%, inset: 16pt, radius: 8pt, fill: fill, body)
#let mathline(body) = panel(align(center, text(size: 28pt, body)), fill: pale)
#let pair(left, right) = grid(columns: (1fr, 1fr), gutter: 14pt, panel(left), panel(right))
#let small(body) = text(size: 16pt, fill: muted, body)
#let source(body) = text(size: 11pt, fill: muted, body)
#let slide(section, heading, body, credit: none) = touying-slide[
  #set text(font: "Helvetica", size: 21pt, fill: rgb("#15243A"))
  #block(above: 0pt, below: 9pt, text(size: 12pt, weight: "bold", fill: teal, section))
  #block(above: 0pt, below: 19pt, text(size: 34pt, weight: "bold", heading))
  #body
  #if credit != none { place(bottom + left, source(credit)) }
]
#let stats(columns, ..cells) = table(
  columns: columns, align: (left, right, right, right),
  inset: (x: 11pt, y: 10pt), stroke: none,
  fill: (x, y) => if y == 0 { pale } else if calc.odd(y) { white },
  ..cells,
)

#let product-eclass = cetz.canvas(length: 1.1cm, {
  import cetz.draw: content, line, rect
  let node-stroke = rgb("#A6B5C4") + 0.9pt
  let edge-stroke = muted + 1pt

  rect((-7, 1.8), (7, 4.2), fill: pale, stroke: teal + 1.1pt, radius: 0.16)
  content((0, 3.72), text(size: 15pt, weight: "bold", fill: teal)[Product e-class])
  rect((-6.1, 2.16), (-1.3, 3.2), fill: white, stroke: node-stroke, radius: 0.12)
  rect((1.3, 2.16), (6.1, 3.2), fill: white, stroke: node-stroke, radius: 0.12)
  content((-3.7, 2.68), [$"mul"(X, Y)$])
  content((3.7, 2.68), [$"mul"(Y, X)$])

  line((-4.7, 2.16), (-4.7, 1), stroke: edge-stroke, mark: (end: ">"))
  line((-2.7, 2.16), (2.7, 1), stroke: edge-stroke, mark: (end: ">"))
  line((2.7, 2.16), (4.7, 1), stroke: edge-stroke, mark: (end: ">"))
  line((4.7, 2.16), (-2.7, 1), stroke: edge-stroke, mark: (end: ">"))

  rect((-6.1, 0), (-1.3, 1), fill: pale, stroke: teal + 1pt, radius: 0.14)
  rect((1.3, 0), (6.1, 1), fill: pale, stroke: teal + 1pt, radius: 0.14)
  content((-3.7, 0.5), text(size: 17pt)[Class $X$ holds $x$])
  content((3.7, 0.5), text(size: 17pt)[Class $Y$ holds $y$])
})

#let factoring-eclass = cetz.canvas(length: 1cm, {
  import cetz.draw: content, line, rect
  let node-stroke = rgb("#A6B5C4") + 0.9pt

  rect((0, 0), (10, 3.4), fill: pale, stroke: teal + 1.1pt, radius: 0.16)
  content((5, 2.9), text(size: 15pt, weight: "bold", fill: teal)[Root e-class before])
  rect((0.55, 1.1), (9.45, 2.3), fill: white, stroke: node-stroke, radius: 0.12)
  content((5, 1.7), [$x y + x z$])

  line((10.45, 1.7), (14.55, 1.7), stroke: teal + 1.6pt, mark: (end: ">"))
  content((12.5, 2.27), text(size: 15pt, weight: "bold", fill: teal)[Factor])

  rect((15, 0), (25, 3.4), fill: pale, stroke: teal + 1.1pt, radius: 0.16)
  content((20, 2.9), text(size: 15pt, weight: "bold", fill: teal)[Same root e-class after])
  rect((15.55, 1.48), (24.45, 2.4), fill: white, stroke: node-stroke, radius: 0.12)
  rect((15.55, 0.32), (24.45, 1.24), fill: white, stroke: node-stroke, radius: 0.12)
  content((20, 1.94), [$x y + x z$])
  content((20, 0.78), [$x (y + z)$])
})

#let proof-pipeline = cetz.canvas(length: 1cm, {
  import cetz.draw: content, line, rect
  let outline = rgb("#A6B5C4") + 0.9pt

  rect((0, 0), (7, 1.35), fill: white, stroke: outline, radius: 0.15)
  rect((9, 0), (16, 1.35), fill: pale, stroke: teal + 1pt, radius: 0.15)
  rect((18, 0), (25, 1.35), fill: white, stroke: outline, radius: 0.15)
  content((3.5, 0.675), [Circuit program])
  content((12.5, 0.675), text(weight: "bold", fill: teal)[R1CS equations])
  content((21.5, 0.675), [Proof generation])
  line((7.25, 0.675), (8.75, 0.675), stroke: teal + 1.3pt, mark: (end: ">"))
  line((16.25, 0.675), (17.75, 0.675), stroke: teal + 1.3pt, mark: (end: ">"))
  content((8, 1.7), text(size: 14pt, fill: muted)[Compile])
  content((17, 1.7), text(size: 14pt, fill: muted)[Use witness])
})

#let direct-compiler-matrix(
  frontends: ([rustc], [clang], [flang]),
  backends: ([RISC-V], [AArch64], [x86]),
) = cetz.canvas(length: 0.45cm, {
  import cetz.draw: content, line, rect
  let outline = rgb("#A6B5C4") + 0.9pt
  let connection = rgb("#91A3B5") + 0.65pt

  // Every source language needs a direct implementation for every target.
  for source-y in (5.6, 3.2, 0.8) {
    for target-y in (5.6, 3.2, 0.8) {
      line((5.5, source-y), (19.5, target-y), stroke: connection, mark: (end: ">"))
    }
  }

  rect((0, 4.85), (5.5, 6.35), fill: white, stroke: outline, radius: 0.14)
  rect((0, 2.45), (5.5, 3.95), fill: white, stroke: outline, radius: 0.14)
  rect((0, 0.05), (5.5, 1.55), fill: white, stroke: outline, radius: 0.14)
  content((2.75, 5.6), text(size: 14pt)[#frontends.at(0)])
  content((2.75, 3.2), text(size: 14pt)[#frontends.at(1)])
  content((2.75, 0.8), text(size: 14pt)[#frontends.at(2)])

  rect((19.5, 4.85), (25, 6.35), fill: pale, stroke: teal + 1pt, radius: 0.14)
  rect((19.5, 2.45), (25, 3.95), fill: pale, stroke: teal + 1pt, radius: 0.14)
  rect((19.5, 0.05), (25, 1.55), fill: pale, stroke: teal + 1pt, radius: 0.14)
  content((22.25, 5.6), text(size: 14pt)[#backends.at(0)])
  content((22.25, 3.2), text(size: 14pt)[#backends.at(1)])
  content((22.25, 0.8), text(size: 14pt)[#backends.at(2)])

  content((12.5, 7.05), text(size: 14pt, weight: "bold", fill: teal)[$n times m$ compilers])
})

#let shared-ir-pipeline(
  frontends: ([rustc], [clang], [flang]),
  backends: ([RISC-V], [AArch64], [x86]),
) = cetz.canvas(length: 0.45cm, {
  import cetz.draw: content, line, rect
  let outline = rgb("#A6B5C4") + 0.9pt
  let connection = rgb("#91A3B5") + 0.85pt

  rect((0, 4.85), (5.5, 6.35), fill: white, stroke: outline, radius: 0.14)
  rect((0, 2.45), (5.5, 3.95), fill: white, stroke: outline, radius: 0.14)
  rect((0, 0.05), (5.5, 1.55), fill: white, stroke: outline, radius: 0.14)
  content((2.75, 5.6), text(size: 14pt)[#frontends.at(0)])
  content((2.75, 3.2), text(size: 14pt)[#frontends.at(1)])
  content((2.75, 0.8), text(size: 14pt)[#frontends.at(2)])

  rect((9, 0.05), (16, 6.35), fill: pale, stroke: teal + 1.1pt, radius: 0.16)
  content((12.5, 3.55), text(size: 17pt, weight: "bold", fill: teal)[Shared IR])
  // content((12.5, 2.65), text(size: 12pt, fill: muted)[e.g., LLZK / MLIR])

  rect((19.5, 4.85), (25, 6.35), fill: white, stroke: outline, radius: 0.14)
  rect((19.5, 2.45), (25, 3.95), fill: white, stroke: outline, radius: 0.14)
  rect((19.5, 0.05), (25, 1.55), fill: white, stroke: outline, radius: 0.14)
  content((22.25, 5.6), text(size: 14pt)[#backends.at(0)])
  content((22.25, 3.2), text(size: 14pt)[#backends.at(1)])
  content((22.25, 0.8), text(size: 14pt)[#backends.at(2)])

  for y in (5.6, 3.2, 0.8) {
    line((5.75, y), (8.75, y), stroke: connection, mark: (end: ">"))
    line((16.25, y), (19.25, y), stroke: connection, mark: (end: ">"))
  }
  content((5, 7.05), text(size: 13pt, weight: "bold", fill: teal)[$n$ frontends])
  content((20, 7.05), text(size: 13pt, weight: "bold", fill: teal)[$m$ backends])
})

#let llzk-direct-matrix = cetz.canvas(length: 0.45cm, {
  import cetz.draw: content, line, rect
  let outline = rgb("#A6B5C4") + 0.9pt
  let connection = rgb("#91A3B5") + 0.65pt

  for source-y in (5.6, 3.2, 0.8) {
    for target-y in (5.6, 1.35) {
      line((5.5, source-y), (19.5, target-y), stroke: connection, mark: (end: ">"))
    }
  }
  rect((0, 4.85), (5.5, 6.35), fill: white, stroke: outline, radius: 0.14)
  rect((0, 2.45), (5.5, 3.95), fill: white, stroke: outline, radius: 0.14)
  rect((0, 0.05), (5.5, 1.55), fill: white, stroke: outline, radius: 0.14)
  content((2.75, 5.6), text(size: 14pt)[Noir])
  content((2.75, 3.2), text(size: 14pt)[Circom])
  content((2.75, 0.8), text(size: 14pt)[Halo2])

  rect((19.5, 4.85), (25, 6.35), fill: pale, stroke: teal + 1pt, radius: 0.14)
  rect((19.5, 0.6), (25, 2.1), fill: pale, stroke: teal + 1pt, radius: 0.14)
  content((22.25, 5.6), text(size: 14pt)[R1CS])
  content((22.25, 1.35), text(size: 14pt)[Others…])
  content((12.5, 7.05), text(size: 14pt, weight: "bold", fill: teal)[$n times m$ compilers])
})

#let llzk-shared-ir = cetz.canvas(length: 0.45cm, {
  import cetz.draw: content, line, rect
  let outline = rgb("#A6B5C4") + 0.9pt
  let connection = rgb("#91A3B5") + 0.85pt

  rect((0, 4.85), (5.5, 6.35), fill: white, stroke: outline, radius: 0.14)
  rect((0, 2.45), (5.5, 3.95), fill: white, stroke: outline, radius: 0.14)
  rect((0, 0.05), (5.5, 1.55), fill: white, stroke: outline, radius: 0.14)
  content((2.75, 5.6), text(size: 14pt)[Noir])
  content((2.75, 3.2), text(size: 14pt)[Circom])
  content((2.75, 0.8), text(size: 14pt)[Halo2])

  rect((9, 0.05), (16, 6.35), fill: pale, stroke: teal + 1.1pt, radius: 0.16)
  content((12.5, 3.55), text(size: 17pt, weight: "bold", fill: teal)[Shared IR])

  rect((19.5, 4.85), (25, 6.35), fill: white, stroke: outline, radius: 0.14)
  rect((19.5, 0.6), (25, 2.1), fill: white, stroke: outline, radius: 0.14)
  content((22.25, 5.6), text(size: 14pt)[R1CS])
  content((22.25, 1.35), text(size: 14pt)[Others…])

  for y in (5.6, 3.2, 0.8) {
    line((5.75, y), (8.75, y), stroke: connection, mark: (end: ">"))
  }
  for y in (5.6, 1.35) {
    line((16.25, y), (19.25, y), stroke: connection, mark: (end: ">"))
  }
  content((5, 7.05), text(size: 13pt, weight: "bold", fill: teal)[$n$ frontends])
  content((20, 7.05), text(size: 13pt, weight: "bold", fill: teal)[$m$ backends])
})

#title-slide[
  
]

#slide([Motivation], [We improved on LLZK. Circom was harder.], [
  Egglog cut MiMC7 from *547 to 365 constraints* against baseline LLZK. Our search after Circom’s `--O2` improved *7 of 65 circuits*.
  #v(12pt)
  A prover must show that a witness satisfies the circuit. Rewriting the same relation can reduce the equations the prover works with.
  #v(8pt)
  #mathline([$x y = u, quad x z = v, quad u + v = o$])
  #v(5pt)
  #mathline([$x(y + z) = o$])
  #v(10pt)
  #small[Factoring replaces three equations with one and preserves the relation on $x$, $y$, $z$, and $o$.]
], credit: [Project benchmarks · README.md · #link("https://docs.circom.io/circom-language/circom-insight/simplification/")[Circom documentation, Constraint simplification]])

#slide([Motivation], [Where R1CS fits in a zero-knowledge proof], [
  A prover can show that a public statement is true while keeping the private evidence, called the *witness*, hidden. The verifier checks the proof against the public statement.
  #v(14pt)
  #align(center, proof-pipeline)
  #v(16pt)
  *Example.* Publish a hash $h$ and prove knowledge of a secret $s$ such that $"Hash"(s) = h$. The circuit compiler expresses the hash computation as finite-field equations in a rank-1 constraint system (R1CS).
  #v(10pt)
  #small[The compiler optimizes these equations before the prover uses them. Equivalent equations can change how much work proof generation requires.]
], credit: [#link("https://docs.circom.io/background/background/")[Circom documentation, Background in zero knowledge] · #link("https://eprint.iacr.org/2016/260")[Groth, 2016]])


// #slide([Motivation], [Different backends reward different costs], [
//   #pair(
//     [*Groth16 / QAP* #linebreak() #small[Rows affect the polynomial domain. Wire count affects witness-indexed work such as multi-scalar multiplication.]],
//     [*Spartan / sparse R1CS* #linebreak() #small[The sparse matrix encoding also depends on how many coefficients are nonzero. Track NNZ alongside rows and columns.]],
//   )
//   #v(16pt)
//   *Example.* Three products reuse the four-term sum $a + b + c + d$. Storing that sum costs one defining constraint and one wire.
//   #v(9pt)
//   #stats((2.5fr, 0.8fr, 1.1fr, 0.8fr),
//     [*Representation*], [*Rows*], [*Extra wires*], [*NNZ*],
//     [Inline the sum in each product], [3], [0], [18],
//     [Store the sum once and reuse it], [4], [1], [15],
//   )
// ], credit: [#link("https://eprint.iacr.org/2016/260")[Groth, 2016] · #link("https://www.microsoft.com/en-us/research/publication/spartan-efficient-and-general-purpose-zksnarks-without-trusted-setup/")[Setty, Spartan, 2020] · Illustrative R1CS counts across A, B, and C])

#slide([Prior work], [Tabby and Circom], [
  #panel[
    *Tabby* compiles to PLONKish circuits. It splits a computation into components, infers partial gadget templates, then uses counterexamples to guide synthesis and check equivalence. Its search targets the size of a PLONKish trace.
  ]
  #v(10pt)
  #panel[
    *Circom* compiles circuit templates to R1CS and generates witness code. Its `--O2` mode already substitutes eligible wires using linear equations. Our Circom experiment starts with those optimized matrices and searches for further reductions.
  ]
], credit: [#link("https://chyanju.github.io/publications/oopsla25-tabby.pdf")[Liu et al., Tabby, OOPSLA 2025] · #link("https://docs.circom.io/circom-language/circom-insight/simplification/")[Circom documentation, Constraint simplification]])

#slide([Prior work], [Traditional Compilers], [
  #pair(
    [*Before LLVM* #linebreak() #align(center, direct-compiler-matrix()) ],
    [*LLVM* #linebreak() #align(center, shared-ir-pipeline()) ],
  )
  #v(14pt)
  #panel[In Zero-Knowledge we have a similar problem, many DSLs have different ways to represent circuits, and all do similar optimizations.]
], credit: [#link("https://mlir.llvm.org/")[MLIR documentation] · #link("https://project-llzk.github.io/llzk-lib/")[LLZK documentation]])

#slide([Prior work], [LLZK], [
  #pair(
    [*Before LLZK* #linebreak() #align(center, llzk-direct-matrix) ],
    [*LLZK* #linebreak() #align(center, llzk-shared-ir) ],
  )
  #v(14pt)
  #panel[LLZK applies this design to zero-knowledge circuits: its dialects sit between circuit-program frontends and lowerings such as R1CS.]
], credit: [#link("https://project-llzk.github.io/llzk-lib/")[LLZK documentation]])


#slide([Prior work], [LLZK and the R1CS representation], [
  *LLZK* is an MLIR-based intermediate representation for zero-knowledge circuits. It represents witness computation and constraints and provides passes that flatten constraints and lower them to R1CS.
  #v(14pt)
  #mathline([$ (A w) circle.small (B w) = C w $])
  #v(8pt)
  Each row enforces one product of two linear forms equal to a third. For $x y = o$, the three forms select $x$, $y$, and $o$ respectively.
  #v(8pt)
  #small[*Rows* count equations. *Columns* index wires in $w$, including constant one. *NNZ* counts the nonzero coefficients across $A$, $B$, and $C$.]
], credit: [#link("https://project-llzk.github.io/llzk-lib/")[LLZK documentation] · #link("https://docs.circom.io/background/background/")[Circom documentation, R1CS background]])

#slide([Prior work], [LLZK has computation and constraints], [
  #pair(
    [*Witness computation: `@compute`* #linebreak() A program that calculates the values for private and internal fields from the inputs. These values form the *witness* supplied by the prover.],
    [*Constraint generation: `@constrain`* #linebreak() Assertions that the witness must satisfy. For example, `constrain.eq` states that two field expressions must be equal.],
  )
  #v(16pt)
  #mathline([`@compute`: $"out" ← a dot b$ #h(40pt) `@constrain`: $"out" = a dot b$])
  #v(14pt)
  #panel[*Why both?* R1CS rows check whether a witness is valid, but do not by themselves calculate its intermediate or auxiliary values. LLZK keeps the computation and constraints aligned while optimization and lowering change the circuit.]
], credit: [LLZK documentation · Syntax: `struct.def`, `compute()`, and `constrain()` · R1CS backend lowering])

#slide([Prior work], [Example: an LLZK AND gate], [
  #pair(
    [*`@compute` builds the witness* #v(8pt)
      ```mlir
      function.def @compute(%a, %b) {
        %self = struct.new
        %v = felt.mul %a, %b
        struct.writem %self[@out] = %v
        function.return %self
      }
      ```
    ],
    [*`@constrain` checks the witness* #v(8pt)
      ```mlir
      function.def @constrain(%self, %a, %b) {
        %out = struct.readm %self[@out]
        %v = felt.mul %a, %b
        constrain.eq %out, %v
      }
      ```
    ],
  )
  #v(16pt)
  #panel[The `@out` struct member becomes a circuit field. `writem` supplies its value; `readm` retrieves that same claimed value so `constrain.eq` can enforce $"out" = a dot b$.]
  #v(8pt)
  #small[Adapted from LLZK’s documented Circom AND-gate example; types and result annotations are omitted for readability.]
], credit: [#link("https://project-llzk.github.io/llzk-lib/")[LLZK documentation] · `doc/doxygen/03_syntax.md`])

#slide([E-graphs and Egglog], [An e-graph stores equivalent expressions], [
  #pair(
    [*E-node* #linebreak() An operator whose operands point to e-classes.],
    [*E-class* #linebreak() A group of e-nodes known to have the same value.],
  )
  #v(12pt)
  #align(center, product-eclass)
  #v(9pt)
  #small[The two product nodes share a class by commutativity. *Congruence* propagates that equality to parent expressions, such as $(x y) + z$ and $(y x) + z$.]
], credit: [#link("https://arxiv.org/abs/2304.04332")[Zhang et al., Better Together, PLDI 2023]])

#slide([E-graphs and Egglog], [Equality saturation searches with rewrite rules], [
  #align(center, factoring-eclass)
  #v(12pt)
  + Seed the e-graph with the original arithmetic.
  + Match rules such as multiplication commutativity and common-factor extraction. Add each result to the corresponding e-class.
  + Propagate equalities to parent nodes and repeat until no new alternatives appear or a budget is reached.
  #v(8pt)
  #small[The original and factored forms remain available for extraction.]
], credit: [#link("https://arxiv.org/abs/2304.04332")[Zhang et al., Better Together, PLDI 2023] · Project source · scripts/egglog_optimizer.py])

#slide([E-graphs and Egglog], [Egglog combines rewriting with relational rules], [
  #pair(
    [*Rewriting* #linebreak() Store arithmetic terms and merge equivalent forms. Extract an expression or a shared graph using a cost model.],
    [*Relational rules* #linebreak() Join facts and derive new facts. For example, match a private wire and a scalar input that feed the same addition.],
  )
  #v(16pt)
  In our pipeline, LLZK sends a typed arithmetic graph to a Python Egglog worker. The worker returns the selected expressions. LLZK rebuilds them and lowers the constraints.
  #v(8pt)
  #small[The arithmetic search handles field constants, addition, subtraction, multiplication, and negation. Other values enter as distinct leaves.]
], credit: [#link("https://arxiv.org/abs/2304.04332")[Zhang et al., Better Together, PLDI 2023] · Project source · README.md])

#slide([LLZK pass tried], [Condense loops with chains of recurrences], [
  The original `--zk-cor-condense` pass ran before loop unrolling and summarized supported static loops by their final values.
  #v(14pt)
  #mathline([$a_(i+1) = a_i dot t quad → quad a_N = a_0 dot t^N$])
  #v(11pt)
  For MiMC7, it emitted a shared multiplication chain for the seventh power. The pass also summarized additive recurrences, such as triangular sums.
  #v(11pt)
  #small[This was an earlier prototype. The current pipeline uses LLZK unrolling followed by Egglog arithmetic rewrites.]
], credit: [Project history · commit f703642 · README.md and src/Transforms/CondenseLoops.cpp])

#slide([LLZK pass added], [Simplify field arithmetic before and after search], [
  #mathline([$x + 0 → x quad x dot 1 → x quad x - x → 0$])
  #v(14pt)
  - The `--zk-field-peephole` pass folds known constants, removes identities, and cancels terms locally.
  - MLIR canonicalization and common subexpression elimination clean the IR and reuse identical computations.
  - The pipeline runs this cleanup both before saturation and after rebuilding the selected expressions.
], credit: [Project source · src/ArithmeticOptimization.cpp · PeepholePass and addArithmeticCleanup])

#slide([E-graph optimization], [Factor products into a single R1CS row], [
  #mathline([$x y + x z → x(y + z) quad x y - x z → x(y - z)$])
  #v(14pt)
  Commuting products exposes factors on either side. Factoring then turns a sum or difference of two products into one product of linear forms.
  #v(12pt)
  #panel[*Example row* #linebreak() Select $x$ in the first factor, $y + z$ in the second factor, and $o$ as the result. The row enforces $o = x(y + z)$.]
], credit: [Project source · scripts/egglog_optimizer.py · r1cs_rewrites])

#slide([E-graph optimization], [Regroup repeated factors to share powers], [
  #mathline([$(a b)b → a(b b)$])
  #v(14pt)
  The targeted reassociation rule exposes squares that can be reused. On MiMC7, the extracted computation uses four multiplications. One such chain is shown below.
  #v(14pt)
  #mathline([$t^2 = t dot t, quad t^4 = t^2 dot t^2, quad t^6 = t^4 dot t^2, quad t^7 = t^6 dot t$])
  #v(10pt)
  #small[This search uses a repeated-factor pattern. General reassociation was outside the implemented rule set.]
], credit: [Project source · scripts/egglog_optimizer.py · repeated-factor rewrite and tests/test_optimizer.py])

#slide([E-graph optimization], [Extract shared arithmetic across roots], [
  The `--zk-egglog-opt` pass imports groups of straight-line field expressions and compares the original graph with tree and shared-graph candidates.
  #v(16pt)
  #pair(
    [*First minimize estimated auxiliaries* #linebreak() Estimate the defining rows needed by degree lowering. Count a reused intermediate once.],
    [*Then compare arithmetic costs* #linebreak() The default search weights count a nonlinear product at 1,000 and linear operations at 1.],
  )
  #v(11pt)
  #small[The estimates guide extraction. The emitted matrices give the actual row, column, and NNZ counts.]
], credit: [Project source · README.md · Rewrites and extraction])

#slide([LLZK pass added], [Shift a private wire to reduce repeated coefficients], [
  #mathline([$s_"next" = s + k + c_"next"$])
  #v(13pt)
  After degree lowering, Egglog matches repeated uses of a private wire plus an input, a constant, or both.
  #v(8pt)
  The wire-shift pass moves the offset into the wire’s defining equality and updates its witness assignment. In MiMC7, it stores the next round’s input at the end of the current round.
  #v(9pt)
  #small[The pass requires a unique quadratic definition, accounts for every use, and applies the shift when it saves coefficients.]
], credit: [Project source · src/ArithmeticOptimization.cpp · EgglogWireShiftPass and scripts/egglog_optimizer.py])

#slide([Experimental R1CS optimization], [Combine rows to cancel terms and eliminate wires], [
  After Circom’s `--O2` substitutions, we look for additional cancellations across quadratic rows. A standalone script groups rows that share private wires, and Egglog identifies pairs with terms that can cancel.
  #v(12pt)
  + Try an invertible row combination over the field.
  + Refactor the new equation into R1CS form and try eliminating a uniquely defined private wire.
  + Accept a move only if it improves one measured cost and increases none.
  #v(10pt)
  #small[The default search combines pairs. The sweep also tried wider windows and combinations of three or four rows.]
], credit: [Project source · scripts/egglog_r1cs_search.py · README.md, Experimental R1CS row search])

#slide([Results], [We beat baseline LLZK on MiMC7], [
  #stats((2.4fr, 1fr, 1fr, 1.14fr),
    [*Experiment*], [*Rows*], [*Columns*], [*NNZ*],
    [Common-factor example], [2 → 1], [6 → 5], [7 → 4],
    [91-round MiMC7, original CoR pass], [547 → 365], [550 → 368], [2,908 → 1,638],
    [91-round MiMC7, Egglog pipeline], [547 → 365], [550 → 368], [2,908 → 1,278],
    [circomlib MiMC7 transcription, wire shift], [364 → 364], [367 → 367], [1,636 → 1,276],
  )
  #v(14pt)
  #small[The Egglog pipeline cuts rows by 33% on the repeated-product input. On the circomlib transcription, which already uses four products per round, the wire shift cuts NNZ by 22% with the same row count.]
], credit: [Project sources · current README.md · historical README.md at f703642 · counts include the constant-one column])

#slide([Results], [Circom’s `--O2` left fewer gains for row search], [
  #pair(
    [*7 of 65 circuits improved* #linebreak() Across the Circom 2.2.2 `--O2` suite, the default search saved 15 rows, 15 columns, and 103 nonzeros in total.],
    [*PointCompress* #linebreak() Rows fell from 692 to 686. Columns fell from 686 to 680, and NNZ fell from 3,340 to 3,280.],
  )
  #v(17pt)
  Wider windows found more pairwise rewrites and timed out more often. Every accepted corpus move combined two equations.
  #v(8pt)
  #small[On MiMC7 specifically, our wire shift also beat the original circomlib circuit’s NNZ and matched a hand-shifted Circom circuit at 1,276 NNZ.]
], credit: [Project sources · R1CS search results and window sweep · README.md, MiMC7 with shifted round state])

#slide([Results], [LLZK gains were concentrated in targeted circuits], [
  #pair(
    [*88 successful pairs* #linebreak() Baseline and optimized lowering produced identical rows, columns, and NNZ on every comparable pair.],
    [*127 coverage regressions* #linebreak() Baseline lowered successfully, but the Egglog run failed or timed out. Worker timeouts, input budgets, and recursion limits accounted for most failures.],
  )
  #v(17pt)
  The largest gains came from changing the arithmetic before LLZK emitted R1CS. Searching after Circom’s optimized output produced smaller, less frequent gains.
  #v(9pt)
  #small[The experiments measured compiler behavior and R1CS matrix costs. Prover runtime remains unmeasured.]
], credit: [Project source · reports/benchmark-suite/SUMMARY.md])

#slide([], "Other Ideas we tried",[
  - Using linear algebra to reduce the number of R1CS constraints
    - Tried a form of tensor analysis over the R1CS $A z dot B z = C z => T (z^T z) = C z$
      - Find linear dependences in the last two dimensions of $T$.
  - Considered improving upon EinsumCheck from zkTransformer.
  -  
])
