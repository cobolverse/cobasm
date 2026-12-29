       IDENTIFICATION DIVISION.
       PROGRAM-ID. COBAS.
      *----------------------------------------------------------------
      * An assembler and linker for x86-64, in COBOL. It reads the
      * assembly that cobasm writes (what GNU as reads, less what
      * cobasm never uses) and writes a static Linux program:
      *
      *     cobas < prog.s > prog
      *     cobas -l < prog.s > prog       and a listing, cobas.lst
      *
      * The bytes and the addresses are those of GNU as and ld.
      * tests/assembler.py holds them to that.
      *
      * How it goes: each line becomes bytes at once, but for jumps,
      * whose size depends on how far they go, and for addresses that
      * aren't known yet. FIT-THE-JUMPS then finds the shortest jumps
      * that reach, LAY-OUT gives every section its address, and
      * FIX-UP writes the addresses into the bytes.
      *----------------------------------------------------------------
       ENVIRONMENT DIVISION.
       INPUT-OUTPUT SECTION.
       FILE-CONTROL.
           SELECT LISTING ASSIGN TO "cobas.lst"
               ORGANIZATION IS LINE SEQUENTIAL.
       DATA DIVISION.
       FILE SECTION.
       FD LISTING.
       01 LISTING-LINE              PIC X(200).
       WORKING-STORAGE SECTION.
       78 MOST-SOURCE               VALUE 4000000.
       78 MOST-BYTES                VALUE 1000000.
       78 MOST-NAMES                VALUE 60000.
       78 MOST-JUMPS                VALUE 60000.
       78 MOST-FIXES                VALUE 90000.
       78 MOST-LINES                VALUE 200000.
       78 SLOTS                     VALUE 131072.
      * The source, and where in it we are.
       01 SRC                       PIC X(4000000).
       01 SRC-LEN                   BINARY-LONG VALUE 0.
       01 P                         BINARY-LONG VALUE 1.
       01 EOL                       BINARY-LONG.
       01 LINE-NO                   BINARY-LONG VALUE 0.
       01 LETTER                        PIC X.
       01 GOT                       BINARY-LONG.
       01 ROOM                      BINARY-LONG.
      * A number and its bytes, lowest first.
       01 BYTE-X.
          05 BYTE-N                 BINARY-CHAR UNSIGNED.
       01 HALF-X.
          05 HALF-N                 BINARY-SHORT UNSIGNED.
       01 WORD-X.
          05 WORD-N                 BINARY-LONG.
       01 WIDE-X.
          05 WIDE-N                 BINARY-DOUBLE.
       01 PAIR REDEFINES WIDE-X.
          05 PAIR-LOW               BINARY-LONG UNSIGNED.
          05 PAIR-HIGH              BINARY-LONG UNSIGNED.
      * What a letter can be: 1 in a name, 2 a digit, 0 neither.
       01 KINDS.
          05 KIND-OF                BINARY-CHAR UNSIGNED OCCURS 256.
       01 LETTERS                   PIC X(55) VALUE
          "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ_.$".
      * The sections: 1 code, 2 constants, 3 data, 4 empty room. A
      * jump isn't among a section's bytes until the end.
       01 S                         BINARY-LONG VALUE 1.
       01 SECTIONS.
          05 SECTION-BYTES          PIC X(1000000) OCCURS 3.
       01 SECTION-FACTS.
          05 SECTION-FACT           OCCURS 4.
             10 S-LEN               BINARY-LONG.
             10 S-ALIGN             BINARY-LONG.
             10 S-AT                BINARY-LONG.
             10 S-SIZE              BINARY-LONG.
             10 S-FILE              BINARY-LONG.
      * Names. N-SECTION: 0 not defined yet, 5 a number. N-JUMPS is
      * how many jumps come before it in its section.
       01 NAMES-N                   BINARY-LONG VALUE 0.
       01 NAME-TABLE.
          05 NAME-ROW               OCCURS 60000.
             10 N-FROM              BINARY-LONG.
             10 N-LEN               BINARY-LONG.
             10 N-SECTION           BINARY-LONG.
             10 N-AT                BINARY-LONG.
             10 N-JUMPS             BINARY-LONG.
             10 N-LINE              BINARY-LONG.
       01 HASH-TABLE.
          05 HASH-SLOT              BINARY-LONG OCCURS 131072.
      * 1: is defined again and again; 1b is the last, 1f the next.
       01 DIGIT-LABELS.
          05 DIGIT-LABEL            OCCURS 100.
             10 LAST-ONE            BINARY-LONG.
             10 NEXT-ONE            BINARY-LONG.
      * Jumps. J-SIZE begins as 2, and grows if it can't reach.
       01 JUMPS-N                   BINARY-LONG VALUE 0.
       01 JUMP-TABLE.
          05 JUMP-ROW               OCCURS 60001.
             10 J-NAME              BINARY-LONG.
             10 J-ADD               BINARY-LONG.
             10 J-AT                BINARY-LONG.
             10 J-CODE              BINARY-LONG.
             10 J-SIZE              BINARY-LONG.
             10 J-BEFORE            BINARY-LONG.
             10 J-LINE              BINARY-LONG.
      * Addresses to write. X-KIND: 1 four bytes from here, 2 four
      * bytes, 3 eight. X-REST: bytes from it to the next instruction.
       01 FIXES-N                   BINARY-LONG VALUE 0.
       01 FIX-TABLE.
          05 FIX-ROW                OCCURS 90000.
             10 X-SECTION           BINARY-LONG.
             10 X-AT                BINARY-LONG.
             10 X-JUMPS             BINARY-LONG.
             10 X-KIND              BINARY-LONG.
             10 X-NAME              BINARY-LONG.
             10 X-ADD               BINARY-LONG.
             10 X-REST              BINARY-LONG.
             10 X-LINE              BINARY-LONG.
      * The listing: where each line's bytes are.
       01 LISTS                     PIC X VALUE "N".
       01 LINES-N                   BINARY-LONG VALUE 0.
       01 LINE-TABLE.
          05 LINE-ROW               OCCURS 200000.
             10 L-LINE              BINARY-LONG.
             10 L-SECTION           BINARY-LONG.
             10 L-AT                BINARY-LONG.
             10 L-JUMPS             BINARY-LONG.
             10 L-LEN               BINARY-LONG.
             10 L-JUMP              BINARY-LONG.
       01 WAS-AT                    BINARY-LONG.
       01 WAS-JUMPS                 BINARY-LONG.
       01 WAS-SECTION               BINARY-LONG.
       01 OUT-NAME                  PIC X(150).
       01 OUT-1                     PIC Z(9)9.
       01 OUT-2                     PIC Z(9)9.
       01 OUT-3                     PIC Z(9)9.
      * A word of the source.
       01 W-FROM                    BINARY-LONG.
       01 W-LEN                     BINARY-LONG.
       01 WORD-IN                   PIC X(12).
       01 HASH                      BINARY-LONG.
       01 NAME-NO                   BINARY-LONG.
      * An expression: a name (0 for none) and a number, which is in
      * E-VALUE if four bytes with a sign can hold it, or in BIG-X.
       01 E-NAME                    BINARY-LONG.
       01 E-VALUE                   BINARY-DOUBLE.
       01 E-WIDE                    BINARY-LONG.
       01 E-SIGN                    BINARY-LONG.
       01 LOW-PART                  BINARY-DOUBLE.
       01 HIGH-PART                 BINARY-DOUBLE.
       01 CARRIED                   BINARY-DOUBLE.
       01 DIGIT                     BINARY-DOUBLE.
       01 RADIX                     BINARY-DOUBLE.
       01 BIG-X                     PIC X(8).
      * The operands. O-KIND: 1 register, 2 number, 3 memory, 4 one
      * of sixteen bytes. Register 99 is %rip.
       01 OPS-N                     BINARY-LONG.
       01 OPERANDS.
          05 OPERAND                OCCURS 3.
             10 O-KIND              BINARY-LONG.
             10 O-SIZE              BINARY-LONG.
             10 O-REG               BINARY-LONG.
             10 O-HIGH              BINARY-LONG.
             10 O-BASE              BINARY-LONG.
             10 O-INDEX             BINARY-LONG.
             10 O-SCALE             BINARY-LONG.
             10 O-NAME              BINARY-LONG.
             10 O-WIDE              BINARY-LONG.
             10 O-STAR              BINARY-LONG.
             10 O-VALUE             BINARY-DOUBLE.
             10 O-BIG               PIC X(8).
       01 R-NO                      BINARY-LONG.
       01 R-SIZE                    BINARY-LONG.
       01 R-HIGH                    BINARY-LONG.
      * The instruction as it is put together.
       01 SIZE-OF                   BINARY-LONG.
       01 PREFIX                    BINARY-LONG.
       01 REX                       BINARY-LONG.
       01 NEEDS-REX                 BINARY-LONG.
       01 NO-REX                    BINARY-LONG.
       01 CLEARS-32                  BINARY-LONG.
       01 TWO-BYTE                  BINARY-LONG.
       01 CODE-NO                   BINARY-LONG.
       01 FIELD                     BINARY-LONG.
       01 M                         BINARY-LONG.
       01 REST                      BINARY-LONG.
       01 INS                       PIC X(24).
       01 INS-LEN                   BINARY-LONG.
       01 REACH                      BINARY-LONG.
       01 LOW-3                     BINARY-LONG.
       01 IMM-SIZE                  BINARY-LONG.
       01 IMM-OP                    BINARY-LONG.
       01 A                         BINARY-LONG.
       01 B                         BINARY-LONG.
       01 I                         BINARY-LONG.
       01 K                         BINARY-LONG.
       01 N                         BINARY-LONG.
       01 T                         BINARY-LONG.
       01 FAR                       BINARY-LONG.
       01 GREW                      BINARY-LONG.
       01 AT-1                      BINARY-LONG.
       01 REPEATS                   BINARY-LONG.
       01 WHY                       PIC X(60).
       01 SHOWN                     PIC Z(8)9.
       01 ARG                       PIC X(20).
      * The file: its head, and five notes of what to load where.
       01 HEAD-X                    PIC X(344) VALUE LOW-VALUES.
       01 FILE-AT                   BINARY-LONG VALUE 0.
       01 NO-BYTES                     PIC X(4096) VALUE LOW-VALUES.
       01 LEFT-OVER                 BINARY-LONG.
       01 H                         BINARY-LONG.
       01 LOAD-FLAGS                BINARY-LONG.
       01 LOAD-FROM                 BINARY-LONG.
       01 LOAD-AT                   BINARY-LONG.
       01 LOAD-FILE                 BINARY-LONG.
       01 LOAD-ROOM                 BINARY-LONG.
      * Registers: name, size, number. 36 to 39 are %ah to %bh.
       01 REGISTER-DATA.
          05 FILLER PIC X(7) VALUE "ah  136".
          05 FILLER PIC X(7) VALUE "al  100".
          05 FILLER PIC X(7) VALUE "ax  200".
          05 FILLER PIC X(7) VALUE "bh  139".
          05 FILLER PIC X(7) VALUE "bl  103".
          05 FILLER PIC X(7) VALUE "bp  205".
          05 FILLER PIC X(7) VALUE "bpl 105".
          05 FILLER PIC X(7) VALUE "bx  203".
          05 FILLER PIC X(7) VALUE "ch  137".
          05 FILLER PIC X(7) VALUE "cl  101".
          05 FILLER PIC X(7) VALUE "cx  201".
          05 FILLER PIC X(7) VALUE "dh  138".
          05 FILLER PIC X(7) VALUE "di  207".
          05 FILLER PIC X(7) VALUE "dil 107".
          05 FILLER PIC X(7) VALUE "dl  102".
          05 FILLER PIC X(7) VALUE "dx  202".
          05 FILLER PIC X(7) VALUE "eax 400".
          05 FILLER PIC X(7) VALUE "ebp 405".
          05 FILLER PIC X(7) VALUE "ebx 403".
          05 FILLER PIC X(7) VALUE "ecx 401".
          05 FILLER PIC X(7) VALUE "edi 407".
          05 FILLER PIC X(7) VALUE "edx 402".
          05 FILLER PIC X(7) VALUE "esi 406".
          05 FILLER PIC X(7) VALUE "esp 404".
          05 FILLER PIC X(7) VALUE "rax 800".
          05 FILLER PIC X(7) VALUE "rbp 805".
          05 FILLER PIC X(7) VALUE "rbx 803".
          05 FILLER PIC X(7) VALUE "rcx 801".
          05 FILLER PIC X(7) VALUE "rdi 807".
          05 FILLER PIC X(7) VALUE "rdx 802".
          05 FILLER PIC X(7) VALUE "rip 899".
          05 FILLER PIC X(7) VALUE "rsi 806".
          05 FILLER PIC X(7) VALUE "rsp 804".
          05 FILLER PIC X(7) VALUE "si  206".
          05 FILLER PIC X(7) VALUE "sil 106".
          05 FILLER PIC X(7) VALUE "sp  204".
          05 FILLER PIC X(7) VALUE "spl 104".
       01 REGISTERS REDEFINES REGISTER-DATA.
          05 REGISTER-ROW           OCCURS 37 ASCENDING KEY G-NAME
                                    INDEXED BY GX.
             10 G-NAME              PIC X(4).
             10 G-SIZE              PIC 9.
             10 G-NO                PIC 99.
      * Instructions: name, and how it is encoded: its class, its
      * opcode, and what else that class wants. A name ends without
      * the letter of its size, if it may have one.
       01 MNEMONIC-DATA.
          05 FILLER PIC X(21) VALUE "adc       01016002000".
          05 FILLER PIC X(21) VALUE "add       01000000000".
          05 FILLER PIC X(21) VALUE "and       01032004000".
          05 FILLER PIC X(21) VALUE "bsf       20188000000".
          05 FILLER PIC X(21) VALUE "bsr       20189000000".
          05 FILLER PIC X(21) VALUE "bswap     21000000000".
          05 FILLER PIC X(21) VALUE "bt        22163004000".
          05 FILLER PIC X(21) VALUE "btc       22187007000".
          05 FILLER PIC X(21) VALUE "btr       22179006000".
          05 FILLER PIC X(21) VALUE "bts       22171005000".
          05 FILLER PIC X(21) VALUE "call      13000000000".
          05 FILLER PIC X(21) VALUE "cbtw      14152001000".
          05 FILLER PIC X(21) VALUE "cld       14252000000".
          05 FILLER PIC X(21) VALUE "cltd      14153000000".
          05 FILLER PIC X(21) VALUE "cltq      14152002000".
          05 FILLER PIC X(21) VALUE "cmova     19071000000".
          05 FILLER PIC X(21) VALUE "cmovae    19067000000".
          05 FILLER PIC X(21) VALUE "cmovb     19066000000".
          05 FILLER PIC X(21) VALUE "cmovbe    19070000000".
          05 FILLER PIC X(21) VALUE "cmovc     19066000000".
          05 FILLER PIC X(21) VALUE "cmove     19068000000".
          05 FILLER PIC X(21) VALUE "cmovg     19079000000".
          05 FILLER PIC X(21) VALUE "cmovge    19077000000".
          05 FILLER PIC X(21) VALUE "cmovl     19076000000".
          05 FILLER PIC X(21) VALUE "cmovle    19078000000".
          05 FILLER PIC X(21) VALUE "cmovna    19070000000".
          05 FILLER PIC X(21) VALUE "cmovnae   19066000000".
          05 FILLER PIC X(21) VALUE "cmovnb    19067000000".
          05 FILLER PIC X(21) VALUE "cmovnbe   19071000000".
          05 FILLER PIC X(21) VALUE "cmovnc    19067000000".
          05 FILLER PIC X(21) VALUE "cmovne    19069000000".
          05 FILLER PIC X(21) VALUE "cmovng    19078000000".
          05 FILLER PIC X(21) VALUE "cmovnge   19076000000".
          05 FILLER PIC X(21) VALUE "cmovnl    19077000000".
          05 FILLER PIC X(21) VALUE "cmovnle   19079000000".
          05 FILLER PIC X(21) VALUE "cmovno    19065000000".
          05 FILLER PIC X(21) VALUE "cmovnp    19075000000".
          05 FILLER PIC X(21) VALUE "cmovns    19073000000".
          05 FILLER PIC X(21) VALUE "cmovnz    19069000000".
          05 FILLER PIC X(21) VALUE "cmovo     19064000000".
          05 FILLER PIC X(21) VALUE "cmovp     19074000000".
          05 FILLER PIC X(21) VALUE "cmovpe    19074000000".
          05 FILLER PIC X(21) VALUE "cmovpo    19075000000".
          05 FILLER PIC X(21) VALUE "cmovs     19072000000".
          05 FILLER PIC X(21) VALUE "cmovz     19068000000".
          05 FILLER PIC X(21) VALUE "cmp       01056007000".
          05 FILLER PIC X(21) VALUE "cmps      15166000000".
          05 FILLER PIC X(21) VALUE "cqto      14153002000".
          05 FILLER PIC X(21) VALUE "cwtd      14153001000".
          05 FILLER PIC X(21) VALUE "cwtl      14152000000".
          05 FILLER PIC X(21) VALUE "dec       06254001000".
          05 FILLER PIC X(21) VALUE "div       06246006000".
          05 FILLER PIC X(21) VALUE "idiv      06246007000".
          05 FILLER PIC X(21) VALUE "imul      07246005000".
          05 FILLER PIC X(21) VALUE "inc       06254000000".
          05 FILLER PIC X(21) VALUE "int3      14204000000".
          05 FILLER PIC X(21) VALUE "ja        12119000000".
          05 FILLER PIC X(21) VALUE "jae       12115000000".
          05 FILLER PIC X(21) VALUE "jb        12114000000".
          05 FILLER PIC X(21) VALUE "jbe       12118000000".
          05 FILLER PIC X(21) VALUE "jc        12114000000".
          05 FILLER PIC X(21) VALUE "je        12116000000".
          05 FILLER PIC X(21) VALUE "jg        12127000000".
          05 FILLER PIC X(21) VALUE "jge       12125000000".
          05 FILLER PIC X(21) VALUE "jl        12124000000".
          05 FILLER PIC X(21) VALUE "jle       12126000000".
          05 FILLER PIC X(21) VALUE "jmp       12235000000".
          05 FILLER PIC X(21) VALUE "jna       12118000000".
          05 FILLER PIC X(21) VALUE "jnae      12114000000".
          05 FILLER PIC X(21) VALUE "jnb       12115000000".
          05 FILLER PIC X(21) VALUE "jnbe      12119000000".
          05 FILLER PIC X(21) VALUE "jnc       12115000000".
          05 FILLER PIC X(21) VALUE "jne       12117000000".
          05 FILLER PIC X(21) VALUE "jng       12126000000".
          05 FILLER PIC X(21) VALUE "jnge      12124000000".
          05 FILLER PIC X(21) VALUE "jnl       12125000000".
          05 FILLER PIC X(21) VALUE "jnle      12127000000".
          05 FILLER PIC X(21) VALUE "jno       12113000000".
          05 FILLER PIC X(21) VALUE "jnp       12123000000".
          05 FILLER PIC X(21) VALUE "jns       12121000000".
          05 FILLER PIC X(21) VALUE "jnz       12117000000".
          05 FILLER PIC X(21) VALUE "jo        12112000000".
          05 FILLER PIC X(21) VALUE "jp        12122000000".
          05 FILLER PIC X(21) VALUE "jpe       12122000000".
          05 FILLER PIC X(21) VALUE "jpo       12123000000".
          05 FILLER PIC X(21) VALUE "jrcxz     30227000000".
          05 FILLER PIC X(21) VALUE "js        12120000000".
          05 FILLER PIC X(21) VALUE "jz        12116000000".
          05 FILLER PIC X(21) VALUE "lea       05000000000".
          05 FILLER PIC X(21) VALUE "leave     14201000000".
          05 FILLER PIC X(21) VALUE "lods      15172000000".
          05 FILLER PIC X(21) VALUE "lzcnt     20189243000".
          05 FILLER PIC X(21) VALUE "mov       02000000000".
          05 FILLER PIC X(21) VALUE "movabs    29000000000".
          05 FILLER PIC X(21) VALUE "movaps    24040000041".
          05 FILLER PIC X(21) VALUE "movd      25000000000".
          05 FILLER PIC X(21) VALUE "movdqa    24111102127".
          05 FILLER PIC X(21) VALUE "movdqu    24111243127".
          05 FILLER PIC X(21) VALUE "movs      15164000000".
          05 FILLER PIC X(21) VALUE "movsbl    17190001004".
          05 FILLER PIC X(21) VALUE "movsbq    17190001008".
          05 FILLER PIC X(21) VALUE "movsbw    17190001002".
          05 FILLER PIC X(21) VALUE "movslq    17099004008".
          05 FILLER PIC X(21) VALUE "movswl    17191002004".
          05 FILLER PIC X(21) VALUE "movswq    17191002008".
          05 FILLER PIC X(21) VALUE "movups    24016000017".
          05 FILLER PIC X(21) VALUE "movzbl    17182001004".
          05 FILLER PIC X(21) VALUE "movzbq    17182001008".
          05 FILLER PIC X(21) VALUE "movzbw    17182001002".
          05 FILLER PIC X(21) VALUE "movzwl    17183002004".
          05 FILLER PIC X(21) VALUE "movzwq    17183002008".
          05 FILLER PIC X(21) VALUE "mul       06246004000".
          05 FILLER PIC X(21) VALUE "neg       06246003000".
          05 FILLER PIC X(21) VALUE "nop       14144000000".
          05 FILLER PIC X(21) VALUE "not       06246002000".
          05 FILLER PIC X(21) VALUE "or        01008001000".
          05 FILLER PIC X(21) VALUE "paddb     23252000000".
          05 FILLER PIC X(21) VALUE "pand      23219000000".
          05 FILLER PIC X(21) VALUE "pandn     23223000000".
          05 FILLER PIC X(21) VALUE "pcmpeqb   23116000000".
          05 FILLER PIC X(21) VALUE "pcmpeqd   23118000000".
          05 FILLER PIC X(21) VALUE "pcmpeqw   23117000000".
          05 FILLER PIC X(21) VALUE "pmaxub    23222000000".
          05 FILLER PIC X(21) VALUE "pminub    23218000000".
          05 FILLER PIC X(21) VALUE "pmovmskb  26215000000".
          05 FILLER PIC X(21) VALUE "pop       11000000000".
          05 FILLER PIC X(21) VALUE "popcnt    20184243000".
          05 FILLER PIC X(21) VALUE "por       23235000000".
          05 FILLER PIC X(21) VALUE "psadbw    23246000000".
          05 FILLER PIC X(21) VALUE "pshufd    27112000000".
          05 FILLER PIC X(21) VALUE "pslldq    28115007000".
          05 FILLER PIC X(21) VALUE "psrldq    28115003000".
          05 FILLER PIC X(21) VALUE "psubb     23248000000".
          05 FILLER PIC X(21) VALUE "punpcklbw 23096000000".
          05 FILLER PIC X(21) VALUE "push      10000000000".
          05 FILLER PIC X(21) VALUE "pxor      23239000000".
          05 FILLER PIC X(21) VALUE "rcl       08000002000".
          05 FILLER PIC X(21) VALUE "rcr       08000003000".
          05 FILLER PIC X(21) VALUE "rep       16243000000".
          05 FILLER PIC X(21) VALUE "repe      16243000000".
          05 FILLER PIC X(21) VALUE "repne     16242000000".
          05 FILLER PIC X(21) VALUE "repnz     16242000000".
          05 FILLER PIC X(21) VALUE "repz      16243000000".
          05 FILLER PIC X(21) VALUE "ret       14195000000".
          05 FILLER PIC X(21) VALUE "rol       08000000000".
          05 FILLER PIC X(21) VALUE "ror       08000001000".
          05 FILLER PIC X(21) VALUE "sal       08000004000".
          05 FILLER PIC X(21) VALUE "sar       08000007000".
          05 FILLER PIC X(21) VALUE "sbb       01024003000".
          05 FILLER PIC X(21) VALUE "scas      15174000000".
          05 FILLER PIC X(21) VALUE "seta      18151000000".
          05 FILLER PIC X(21) VALUE "setae     18147000000".
          05 FILLER PIC X(21) VALUE "setb      18146000000".
          05 FILLER PIC X(21) VALUE "setbe     18150000000".
          05 FILLER PIC X(21) VALUE "setc      18146000000".
          05 FILLER PIC X(21) VALUE "sete      18148000000".
          05 FILLER PIC X(21) VALUE "setg      18159000000".
          05 FILLER PIC X(21) VALUE "setge     18157000000".
          05 FILLER PIC X(21) VALUE "setl      18156000000".
          05 FILLER PIC X(21) VALUE "setle     18158000000".
          05 FILLER PIC X(21) VALUE "setna     18150000000".
          05 FILLER PIC X(21) VALUE "setnae    18146000000".
          05 FILLER PIC X(21) VALUE "setnb     18147000000".
          05 FILLER PIC X(21) VALUE "setnbe    18151000000".
          05 FILLER PIC X(21) VALUE "setnc     18147000000".
          05 FILLER PIC X(21) VALUE "setne     18149000000".
          05 FILLER PIC X(21) VALUE "setng     18158000000".
          05 FILLER PIC X(21) VALUE "setnge    18156000000".
          05 FILLER PIC X(21) VALUE "setnl     18157000000".
          05 FILLER PIC X(21) VALUE "setnle    18159000000".
          05 FILLER PIC X(21) VALUE "setno     18145000000".
          05 FILLER PIC X(21) VALUE "setnp     18155000000".
          05 FILLER PIC X(21) VALUE "setns     18153000000".
          05 FILLER PIC X(21) VALUE "setnz     18149000000".
          05 FILLER PIC X(21) VALUE "seto      18144000000".
          05 FILLER PIC X(21) VALUE "setp      18154000000".
          05 FILLER PIC X(21) VALUE "setpe     18154000000".
          05 FILLER PIC X(21) VALUE "setpo     18155000000".
          05 FILLER PIC X(21) VALUE "sets      18152000000".
          05 FILLER PIC X(21) VALUE "setz      18148000000".
          05 FILLER PIC X(21) VALUE "shl       08000004000".
          05 FILLER PIC X(21) VALUE "shld      09164000000".
          05 FILLER PIC X(21) VALUE "shr       08000005000".
          05 FILLER PIC X(21) VALUE "shrd      09172000000".
          05 FILLER PIC X(21) VALUE "std       14253000000".
          05 FILLER PIC X(21) VALUE "stos      15170000000".
          05 FILLER PIC X(21) VALUE "sub       01040005000".
          05 FILLER PIC X(21) VALUE "syscall   14005003000".
          05 FILLER PIC X(21) VALUE "test      03000000000".
          05 FILLER PIC X(21) VALUE "tzcnt     20188243000".
          05 FILLER PIC X(21) VALUE "ud2       14011003000".
          05 FILLER PIC X(21) VALUE "xchg      04000000000".
          05 FILLER PIC X(21) VALUE "xor       01048006000".
       01 MNEMONICS REDEFINES MNEMONIC-DATA.
          05 MNEMONIC               OCCURS 193 ASCENDING KEY I-NAME
                                    INDEXED BY IX.
             10 I-NAME              PIC X(10).
             10 I-CLASS             PIC 99.
             10 I-CODE              PIC 999.
             10 I-MORE              PIC 999.
             10 I-SIZE              PIC 999.
       01 OP-CLASS                  BINARY-LONG.
       01 OP-CODE                   BINARY-LONG.
       01 OP-MORE                   BINARY-LONG.
       01 OP-SIZE                   BINARY-LONG.
       PROCEDURE DIVISION.
       MAIN-LINE.
           PERFORM START-UP
           PERFORM READ-THE-SOURCE
           PERFORM ASSEMBLE-A-LINE UNTIL P > SRC-LEN
           PERFORM FIT-THE-JUMPS
           PERFORM LAY-OUT
           PERFORM FIX-UP
           PERFORM WRITE-THE-FILE
           IF LISTS = "Y"
               PERFORM WRITE-THE-LISTING
           END-IF
           STOP RUN.

       START-UP.
           INITIALIZE KINDS SECTION-FACTS HASH-TABLE DIGIT-LABELS
           PERFORM VARYING I FROM 1 BY 1 UNTIL I > 55
               MOVE LETTERS(I:1) TO BYTE-X
               MOVE BYTE-N TO K
               MOVE 1 TO KIND-OF(K + 1)
           END-PERFORM
           PERFORM VARYING I FROM 49 BY 1 UNTIL I > 58
               MOVE 2 TO KIND-OF(I)
           END-PERFORM
           PERFORM VARYING I FROM 1 BY 1 UNTIL I > 4
               MOVE 1 TO S-ALIGN(I)
           END-PERFORM
           ACCEPT ARG FROM COMMAND-LINE
           IF ARG = "-l"
               MOVE "Y" TO LISTS
           END-IF.

       READ-THE-SOURCE.
           MOVE 1 TO GOT
           PERFORM UNTIL GOT < 1
               COMPUTE ROOM = MOST-SOURCE - SRC-LEN - 1
               IF ROOM < 1
                   MOVE "the source is too long" TO WHY
                   PERFORM GIVE-UP
               END-IF
               IF ROOM > 65536
                   MOVE 65536 TO ROOM
               END-IF
               CALL "read" USING BY VALUE 0
                    BY REFERENCE SRC(SRC-LEN + 1:1)
                    BY VALUE ROOM RETURNING GOT
               IF GOT > 0
                   ADD GOT TO SRC-LEN
               END-IF
           END-PERFORM
           ADD 1 TO SRC-LEN
           MOVE X"0A" TO SRC(SRC-LEN:1).

       GIVE-UP.
           MOVE LINE-NO TO SHOWN
           DISPLAY "cobas: line " FUNCTION TRIM(SHOWN) ": "
                   FUNCTION TRIM(WHY) UPON SYSERR
           MOVE 1 TO RETURN-CODE
           STOP RUN.

      *----------------------------------------------------------------
      * Lines and words
      *----------------------------------------------------------------
       ASSEMBLE-A-LINE.
           ADD 1 TO LINE-NO
           MOVE P TO EOL
           PERFORM UNTIL SRC(EOL:1) = X"0A"
               ADD 1 TO EOL
           END-PERFORM
           MOVE S TO WAS-SECTION
           MOVE S-LEN(S) TO WAS-AT
           MOVE JUMPS-N TO WAS-JUMPS
           PERFORM SKIP-BLANKS
           MOVE SRC(P:1) TO LETTER
           PERFORM UNTIL LETTER = X"0A" OR LETTER = "#"
               PERFORM TAKE-A-WORD
               IF W-LEN = 0
                   MOVE "this is not an instruction" TO WHY
                   PERFORM GIVE-UP
               END-IF
               IF SRC(P:1) = ":"
                   PERFORM DEFINE-A-LABEL
                   ADD 1 TO P
                   PERFORM SKIP-BLANKS
                   MOVE SRC(P:1) TO LETTER
               ELSE
                   IF SRC(W-FROM:1) = "."
                       PERFORM DO-A-DIRECTIVE
                       MOVE X"0A" TO LETTER
                   ELSE
                       PERFORM DO-AN-INSTRUCTION
                       MOVE SRC(P:1) TO LETTER
                   END-IF
               END-IF
           END-PERFORM
           IF LISTS = "Y" AND S = WAS-SECTION
               IF S-LEN(S) > WAS-AT OR JUMPS-N > WAS-JUMPS
                   PERFORM LIST-THE-LINE
               END-IF
           END-IF
           COMPUTE P = EOL + 1.

       LIST-THE-LINE.
           IF LINES-N < MOST-LINES
               ADD 1 TO LINES-N
               MOVE LINE-NO TO L-LINE(LINES-N)
               MOVE S TO L-SECTION(LINES-N)
               MOVE WAS-AT TO L-AT(LINES-N)
               MOVE WAS-JUMPS TO L-JUMPS(LINES-N)
               COMPUTE L-LEN(LINES-N) = S-LEN(S) - WAS-AT
               IF JUMPS-N > WAS-JUMPS
                   MOVE JUMPS-N TO L-JUMP(LINES-N)
               ELSE
                   MOVE 0 TO L-JUMP(LINES-N)
               END-IF
           END-IF.

       SKIP-BLANKS.
           PERFORM UNTIL SRC(P:1) NOT = " " AND SRC(P:1) NOT = X"09"
               ADD 1 TO P
           END-PERFORM.

      * The word at P: W-FROM and W-LEN, and WORD-IN if it is short.
       TAKE-A-WORD.
           MOVE P TO W-FROM
           MOVE SRC(P:1) TO BYTE-X
           MOVE BYTE-N TO K
           PERFORM UNTIL KIND-OF(K + 1) = 0
               ADD 1 TO P
               MOVE SRC(P:1) TO BYTE-X
               MOVE BYTE-N TO K
           END-PERFORM
           COMPUTE W-LEN = P - W-FROM
           IF W-LEN > 0 AND W-LEN < 13
               MOVE SRC(W-FROM:W-LEN) TO WORD-IN
           ELSE
               MOVE SPACES TO WORD-IN
           END-IF.

       DEFINE-A-LABEL.
           MOVE SRC(W-FROM:1) TO LETTER
           IF LETTER >= "0" AND LETTER <= "9"
               PERFORM DIGITS-OF-A-LABEL
               IF NEXT-ONE(N) = 0
                   PERFORM ADD-A-NAME
                   MOVE 0 TO N-LEN(NAMES-N)
                   MOVE NAMES-N TO NEXT-ONE(N)
               END-IF
               MOVE NEXT-ONE(N) TO NAME-NO
               MOVE NAME-NO TO LAST-ONE(N)
               MOVE 0 TO NEXT-ONE(N)
           ELSE
               PERFORM FIND-THE-NAME
               IF N-SECTION(NAME-NO) NOT = 0
                   MOVE "this name is defined twice" TO WHY
                   PERFORM GIVE-UP
               END-IF
           END-IF
           MOVE S TO N-SECTION(NAME-NO)
           MOVE S-LEN(S) TO N-AT(NAME-NO)
           IF S = 1
               MOVE JUMPS-N TO N-JUMPS(NAME-NO)
           ELSE
               MOVE 0 TO N-JUMPS(NAME-NO)
           END-IF.

      * N is one more than the number before a digit label's f or b.
       DIGITS-OF-A-LABEL.
           MOVE 0 TO N
           PERFORM VARYING I FROM W-FROM BY 1
                   UNTIL SRC(I:1) < "0" OR SRC(I:1) > "9"
               MOVE SRC(I:1) TO BYTE-X
               MOVE BYTE-N TO K
               COMPUTE N = N * 10 + K - 48
               IF N > 99
                   MOVE "digit labels go up to 99" TO WHY
                   PERFORM GIVE-UP
               END-IF
           END-PERFORM
           ADD 1 TO N.

       ADD-A-NAME.
           IF NAMES-N >= MOST-NAMES
               MOVE "too many names" TO WHY
               PERFORM GIVE-UP
           END-IF
           ADD 1 TO NAMES-N
           MOVE W-FROM TO N-FROM(NAMES-N)
           MOVE W-LEN TO N-LEN(NAMES-N)
           MOVE 0 TO N-SECTION(NAMES-N)
           MOVE LINE-NO TO N-LINE(NAMES-N).

      * NAME-NO is the word's, which is new if nobody used it before.
       FIND-THE-NAME.
           MOVE W-LEN TO HASH
           PERFORM VARYING I FROM W-FROM BY 1 UNTIL I >= P
               MOVE SRC(I:1) TO BYTE-X
               MOVE BYTE-N TO K
               COMPUTE HASH = FUNCTION MOD(HASH * 31 + K, 16777216)
           END-PERFORM
           COMPUTE HASH = FUNCTION MOD(HASH, SLOTS) + 1
           MOVE 0 TO NAME-NO
           PERFORM UNTIL NAME-NO NOT = 0
               MOVE HASH-SLOT(HASH) TO T
               IF T = 0
                   PERFORM ADD-A-NAME
                   MOVE NAMES-N TO HASH-SLOT(HASH) NAME-NO
               ELSE
                   IF N-LEN(T) = W-LEN AND
                      SRC(N-FROM(T):W-LEN) = SRC(W-FROM:W-LEN)
                       MOVE T TO NAME-NO
                   ELSE
                       ADD 1 TO HASH
                       IF HASH > SLOTS
                           MOVE 1 TO HASH
                       END-IF
                   END-IF
               END-IF
           END-PERFORM.

      *----------------------------------------------------------------
      * Numbers and names: 12, -0x1f, LABEL+8, 1f
      *----------------------------------------------------------------
       TAKE-AN-EXPRESSION.
           MOVE 0 TO E-NAME E-VALUE E-WIDE
           MOVE 1 TO E-SIGN
           PERFORM SKIP-BLANKS
           MOVE SRC(P:1) TO LETTER
           IF LETTER = "-" OR LETTER = "+"
               IF LETTER = "-"
                   MOVE -1 TO E-SIGN
               END-IF
               ADD 1 TO P
           END-IF
           PERFORM TAKE-A-TERM
           PERFORM SKIP-BLANKS
           PERFORM UNTIL SRC(P:1) NOT = "+" AND SRC(P:1) NOT = "-"
               IF SRC(P:1) = "-"
                   MOVE -1 TO E-SIGN
               ELSE
                   MOVE 1 TO E-SIGN
               END-IF
               ADD 1 TO P
               PERFORM SKIP-BLANKS
               IF SRC(P:1) = "-"
                   COMPUTE E-SIGN = 0 - E-SIGN
                   ADD 1 TO P
               END-IF
               PERFORM TAKE-A-TERM
               PERFORM SKIP-BLANKS
           END-PERFORM.

       TAKE-A-TERM.
           PERFORM SKIP-BLANKS
           PERFORM TAKE-A-WORD
           IF W-LEN = 0
               MOVE "a number or a name is missing" TO WHY
               PERFORM GIVE-UP
           END-IF
           MOVE SRC(W-FROM:1) TO LETTER
           IF LETTER >= "0" AND LETTER <= "9"
               MOVE SRC(P - 1:1) TO LETTER
               IF (LETTER = "f" OR LETTER = "b") AND
                  SRC(W-FROM:2) NOT = "0x"
                   PERFORM USE-A-DIGIT-LABEL
               ELSE
                   PERFORM TAKE-A-NUMBER
               END-IF
           ELSE
               PERFORM FIND-THE-NAME
               IF N-SECTION(NAME-NO) = 5
                   COMPUTE E-VALUE = E-VALUE + E-SIGN * N-AT(NAME-NO)
               ELSE
                   IF E-NAME NOT = 0 OR E-SIGN < 0
                       MOVE "one name to a sum" TO WHY
                       PERFORM GIVE-UP
                   END-IF
                   MOVE NAME-NO TO E-NAME
               END-IF
           END-IF.

       USE-A-DIGIT-LABEL.
           PERFORM DIGITS-OF-A-LABEL
           IF LETTER = "b"
               MOVE LAST-ONE(N) TO E-NAME
               IF E-NAME = 0
                   MOVE "there is no such label before this" TO WHY
                   PERFORM GIVE-UP
               END-IF
           ELSE
               IF NEXT-ONE(N) = 0
                   PERFORM ADD-A-NAME
                   MOVE 0 TO N-LEN(NAMES-N)
                   MOVE NAMES-N TO NEXT-ONE(N)
               END-IF
               MOVE NEXT-ONE(N) TO E-NAME
           END-IF.

      * Up to 64 bits, more than eighteen digits: in two halves.
       TAKE-A-NUMBER.
           MOVE 0 TO LOW-PART HIGH-PART
           MOVE 10 TO RADIX
           MOVE W-FROM TO I
           IF W-LEN > 2 AND SRC(W-FROM:2) = "0x"
               MOVE 16 TO RADIX
               ADD 2 TO I
           END-IF
           PERFORM UNTIL I >= P
               MOVE SRC(I:1) TO BYTE-X
               MOVE BYTE-N TO DIGIT
               EVALUATE TRUE
                   WHEN DIGIT < 58
                       SUBTRACT 48 FROM DIGIT
                   WHEN DIGIT > 96
                       SUBTRACT 87 FROM DIGIT
                   WHEN OTHER
                       SUBTRACT 55 FROM DIGIT
               END-EVALUATE
               IF DIGIT < 0 OR DIGIT >= RADIX
                   MOVE "this is not a number" TO WHY
                   PERFORM GIVE-UP
               END-IF
               COMPUTE LOW-PART = LOW-PART * RADIX + DIGIT
               DIVIDE LOW-PART BY 4294967296 GIVING CARRIED
               COMPUTE LOW-PART = LOW-PART - CARRIED * 4294967296
               COMPUTE HIGH-PART = HIGH-PART * RADIX + CARRIED
               IF HIGH-PART > 4294967295
                   MOVE "this number needs more than 64 bits" TO WHY
                   PERFORM GIVE-UP
               END-IF
               ADD 1 TO I
           END-PERFORM
           IF E-SIGN < 0 AND (LOW-PART > 0 OR HIGH-PART > 0)
               COMPUTE LOW-PART = 4294967296 - LOW-PART
               COMPUTE HIGH-PART = 4294967295 - HIGH-PART
               IF LOW-PART = 4294967296
                   MOVE 0 TO LOW-PART
                   ADD 1 TO HIGH-PART
               END-IF
           END-IF
           IF HIGH-PART = 0
               ADD LOW-PART TO E-VALUE
           ELSE
               IF HIGH-PART = 4294967295 AND LOW-PART >= 2147483648
                   COMPUTE E-VALUE = E-VALUE + LOW-PART - 4294967296
               ELSE
                   MOVE 1 TO E-WIDE
                   MOVE LOW-PART TO PAIR-LOW
                   MOVE HIGH-PART TO PAIR-HIGH
                   MOVE WIDE-X TO BIG-X
               END-IF
           END-IF.

      *----------------------------------------------------------------
      * Directives
      *----------------------------------------------------------------
       DO-A-DIRECTIVE.
           PERFORM SKIP-BLANKS
           EVALUATE WORD-IN
               WHEN ".text"
                   MOVE 1 TO S
               WHEN ".data"
                   MOVE 3 TO S
               WHEN ".bss"
                   MOVE 4 TO S
               WHEN ".section"
                   PERFORM CHOOSE-A-SECTION
               WHEN ".globl"
               WHEN ".global"
               WHEN ".type"
               WHEN ".size"
               WHEN ".file"
               WHEN ".loc"
                   CONTINUE
               WHEN ".balign"
               WHEN ".align"
                   PERFORM ALIGN-HERE
               WHEN ".byte"
                   MOVE 1 TO IMM-SIZE
                   PERFORM TAKE-DATA
               WHEN ".word"
               WHEN ".short"
                   MOVE 2 TO IMM-SIZE
                   PERFORM TAKE-DATA
               WHEN ".long"
                   MOVE 4 TO IMM-SIZE
                   PERFORM TAKE-DATA
               WHEN ".quad"
                   MOVE 8 TO IMM-SIZE
                   PERFORM TAKE-DATA
               WHEN ".ascii"
                   PERFORM TAKE-TEXT
               WHEN ".asciz"
               WHEN ".string"
                   PERFORM TAKE-TEXT
                   MOVE X"00" TO INS
                   MOVE 1 TO INS-LEN
                   PERFORM PUT-THE-BYTES
               WHEN ".skip"
               WHEN ".zero"
               WHEN ".space"
                   PERFORM SKIP-ROOM
               WHEN ".fill"
                   PERFORM FILL-ROOM
               WHEN ".set"
               WHEN ".equ"
                   PERFORM SET-A-NAME
               WHEN OTHER
                   MOVE "this directive is not one cobas knows" TO WHY
                   PERFORM GIVE-UP
           END-EVALUATE.

       CHOOSE-A-SECTION.
           PERFORM TAKE-A-WORD
           EVALUATE WORD-IN
               WHEN ".text"
                   MOVE 1 TO S
               WHEN ".rodata"
                   MOVE 2 TO S
               WHEN ".data"
                   MOVE 3 TO S
               WHEN ".bss"
                   MOVE 4 TO S
               WHEN ".note.GNU"
                   CONTINUE
               WHEN OTHER
                   MOVE "this section is not one cobas knows" TO WHY
                   PERFORM GIVE-UP
           END-EVALUATE.

       ALIGN-HERE.
           PERFORM TAKE-AN-EXPRESSION
           MOVE E-VALUE TO N
           IF S = 1 AND (JUMPS-N > 0 OR S-LEN(1) > 0)
               MOVE "code can't be aligned" TO WHY
               PERFORM GIVE-UP
           END-IF
           IF N > S-ALIGN(S)
               MOVE N TO S-ALIGN(S)
           END-IF
           COMPUTE N = FUNCTION MOD(N - FUNCTION MOD(S-LEN(S), N), N)
           PERFORM PUT-ZEROS.

      * N zero bytes. The buffers begin as zeros, but not in GnuCOBOL.
       PUT-ZEROS.
           IF S < 4 AND N > 0
               IF S-LEN(S) + N > MOST-BYTES
                   MOVE "the program is too big" TO WHY
                   PERFORM GIVE-UP
               END-IF
               MOVE LOW-VALUES TO SECTION-BYTES(S)(S-LEN(S) + 1:N)
           END-IF
           ADD N TO S-LEN(S).

       SKIP-ROOM.
           PERFORM TAKE-AN-EXPRESSION
           MOVE E-VALUE TO N
           PERFORM PUT-ZEROS.

      * .fill times, size, value
       FILL-ROOM.
           PERFORM TAKE-AN-EXPRESSION
           MOVE E-VALUE TO REPEATS
           MOVE 1 TO IMM-SIZE
           MOVE 0 TO E-VALUE
           IF SRC(P:1) = ","
               ADD 1 TO P
               PERFORM TAKE-AN-EXPRESSION
               MOVE E-VALUE TO IMM-SIZE
               MOVE 0 TO E-VALUE
               IF SRC(P:1) = ","
                   ADD 1 TO P
                   PERFORM TAKE-AN-EXPRESSION
               END-IF
           END-IF
           PERFORM REPEATS TIMES
               MOVE 0 TO INS-LEN
               PERFORM PUT-AN-EXPRESSION
               PERFORM PUT-THE-BYTES
           END-PERFORM.

       SET-A-NAME.
           PERFORM TAKE-A-WORD
           PERFORM FIND-THE-NAME
           MOVE NAME-NO TO B
           PERFORM SKIP-BLANKS
           ADD 1 TO P
           PERFORM TAKE-AN-EXPRESSION
           IF E-NAME NOT = 0 OR E-WIDE NOT = 0
               MOVE "a name can be set to a small number" TO WHY
               PERFORM GIVE-UP
           END-IF
           MOVE 5 TO N-SECTION(B)
           MOVE E-VALUE TO N-AT(B)
           MOVE 0 TO N-JUMPS(B).

       TAKE-DATA.
           MOVE "," TO LETTER
           PERFORM UNTIL LETTER NOT = ","
               PERFORM TAKE-AN-EXPRESSION
               MOVE 0 TO INS-LEN REST
               PERFORM PUT-AN-EXPRESSION
               PERFORM PUT-THE-BYTES
               MOVE SRC(P:1) TO LETTER
               ADD 1 TO P
           END-PERFORM.

      * The expression, IMM-SIZE bytes of it, onto the instruction.
       PUT-AN-EXPRESSION.
           IF E-NAME NOT = 0
               MOVE E-NAME TO NAME-NO
               MOVE E-VALUE TO N
               IF IMM-SIZE = 8
                   MOVE 3 TO K
               ELSE
                   MOVE 2 TO K
               END-IF
               IF IMM-SIZE < 4
                   MOVE "an address needs four bytes" TO WHY
                   PERFORM GIVE-UP
               END-IF
               PERFORM ADD-A-FIX
               MOVE LOW-VALUES TO INS(INS-LEN + 1:IMM-SIZE)
           ELSE
               IF E-WIDE = 0
                   MOVE E-VALUE TO WIDE-N
                   MOVE WIDE-X TO BIG-X
               END-IF
               MOVE BIG-X(1:IMM-SIZE) TO INS(INS-LEN + 1:IMM-SIZE)
           END-IF
           ADD IMM-SIZE TO INS-LEN.

      * An address to be written later, where the instruction is now:
      * NAME-NO + N, of kind K.
       ADD-A-FIX.
           IF FIXES-N >= MOST-FIXES
               MOVE "too many addresses" TO WHY
               PERFORM GIVE-UP
           END-IF
           ADD 1 TO FIXES-N
           MOVE S TO X-SECTION(FIXES-N)
           COMPUTE X-AT(FIXES-N) = S-LEN(S) + INS-LEN
           MOVE JUMPS-N TO X-JUMPS(FIXES-N)
           MOVE K TO X-KIND(FIXES-N)
           MOVE NAME-NO TO X-NAME(FIXES-N)
           MOVE N TO X-ADD(FIXES-N)
           MOVE REST TO X-REST(FIXES-N)
           MOVE LINE-NO TO X-LINE(FIXES-N).

       PUT-THE-BYTES.
           IF S = 4
               MOVE "there are no bytes in .bss" TO WHY
               PERFORM GIVE-UP
           END-IF
           IF S-LEN(S) + INS-LEN > MOST-BYTES
               MOVE "the program is too big" TO WHY
               PERFORM GIVE-UP
           END-IF
           MOVE INS(1:INS-LEN)
             TO SECTION-BYTES(S)(S-LEN(S) + 1:INS-LEN)
           ADD INS-LEN TO S-LEN(S).

       TAKE-TEXT.
           PERFORM SKIP-BLANKS
           IF SRC(P:1) NOT = QUOTE
               MOVE "text goes between quotes" TO WHY
               PERFORM GIVE-UP
           END-IF
           ADD 1 TO P
           MOVE 1 TO INS-LEN
           PERFORM UNTIL SRC(P:1) = QUOTE
               IF P >= EOL
                   MOVE "the text has no end" TO WHY
                   PERFORM GIVE-UP
               END-IF
               MOVE SRC(P:1) TO INS(1:1)
               IF INS(1:1) = X"5C"
                   ADD 1 TO P
                   EVALUATE SRC(P:1)
                       WHEN "n" MOVE X"0A" TO INS(1:1)
                       WHEN "t" MOVE X"09" TO INS(1:1)
                       WHEN "r" MOVE X"0D" TO INS(1:1)
                       WHEN "0" MOVE X"00" TO INS(1:1)
                       WHEN OTHER MOVE SRC(P:1) TO INS(1:1)
                   END-EVALUATE
               END-IF
               PERFORM PUT-THE-BYTES
               ADD 1 TO P
           END-PERFORM
           ADD 1 TO P.

      *----------------------------------------------------------------
      * Operands
      *----------------------------------------------------------------
       TAKE-THE-OPERANDS.
           MOVE 0 TO OPS-N
           PERFORM SKIP-BLANKS
           MOVE "," TO LETTER
           IF SRC(P:1) = X"0A" OR SRC(P:1) = "#"
               MOVE " " TO LETTER
           END-IF
           PERFORM UNTIL LETTER NOT = ","
               IF OPS-N = 3
                   MOVE "too many operands" TO WHY
                   PERFORM GIVE-UP
               END-IF
               ADD 1 TO OPS-N
               INITIALIZE OPERAND(OPS-N)
               PERFORM TAKE-AN-OPERAND
               PERFORM SKIP-BLANKS
               MOVE SRC(P:1) TO LETTER
               IF LETTER = ","
                   ADD 1 TO P
               END-IF
           END-PERFORM
           IF LETTER NOT = " " AND LETTER NOT = X"0A"
              AND LETTER NOT = "#"
               MOVE "something is left over on this line" TO WHY
               PERFORM GIVE-UP
           END-IF.

       TAKE-AN-OPERAND.
           PERFORM SKIP-BLANKS
           IF SRC(P:1) = "*"
               MOVE 1 TO O-STAR(OPS-N)
               ADD 1 TO P
           END-IF
           MOVE -1 TO O-BASE(OPS-N) O-INDEX(OPS-N)
           EVALUATE SRC(P:1)
               WHEN "%"
                   PERFORM TAKE-A-REGISTER
                   IF R-SIZE = 16
                       MOVE 4 TO O-KIND(OPS-N)
                   ELSE
                       MOVE 1 TO O-KIND(OPS-N)
                   END-IF
                   MOVE R-SIZE TO O-SIZE(OPS-N)
                   MOVE R-NO TO O-REG(OPS-N)
                   MOVE R-HIGH TO O-HIGH(OPS-N)
               WHEN "$"
                   ADD 1 TO P
                   PERFORM TAKE-AN-EXPRESSION
                   MOVE 2 TO O-KIND(OPS-N)
                   MOVE E-NAME TO O-NAME(OPS-N)
                   MOVE E-VALUE TO O-VALUE(OPS-N)
                   MOVE E-WIDE TO O-WIDE(OPS-N)
                   MOVE BIG-X TO O-BIG(OPS-N)
               WHEN OTHER
                   PERFORM TAKE-A-PLACE
           END-EVALUATE.

      * 8(%rax,%rbx,4), NAME+8(%rip), or a name alone.
       TAKE-A-PLACE.
           MOVE 3 TO O-KIND(OPS-N)
           IF SRC(P:1) NOT = "("
               PERFORM TAKE-AN-EXPRESSION
               IF E-WIDE NOT = 0 OR E-VALUE < -2147483648
                  OR E-VALUE > 4294967295
                   MOVE "this address is too far" TO WHY
                   PERFORM GIVE-UP
               END-IF
               MOVE E-NAME TO O-NAME(OPS-N)
               MOVE E-VALUE TO O-VALUE(OPS-N)
           END-IF
           IF SRC(P:1) = "("
               ADD 1 TO P
               PERFORM SKIP-BLANKS
               IF SRC(P:1) = "%"
                   PERFORM TAKE-A-REGISTER
                   PERFORM CHECK-AN-ADDRESS-REGISTER
                   MOVE R-NO TO O-BASE(OPS-N)
                   PERFORM SKIP-BLANKS
               END-IF
               IF SRC(P:1) = ","
                   ADD 1 TO P
                   PERFORM SKIP-BLANKS
                   PERFORM TAKE-A-REGISTER
                   PERFORM CHECK-AN-ADDRESS-REGISTER
                   IF R-NO = 4 OR R-NO = 99
                       MOVE "that can't be an index" TO WHY
                       PERFORM GIVE-UP
                   END-IF
                   MOVE R-NO TO O-INDEX(OPS-N)
                   PERFORM SKIP-BLANKS
                   IF SRC(P:1) = ","
                       ADD 1 TO P
                       PERFORM TAKE-AN-EXPRESSION
                       EVALUATE E-VALUE
                           WHEN 1 MOVE 0 TO O-SCALE(OPS-N)
                           WHEN 2 MOVE 1 TO O-SCALE(OPS-N)
                           WHEN 4 MOVE 2 TO O-SCALE(OPS-N)
                           WHEN 8 MOVE 3 TO O-SCALE(OPS-N)
                           WHEN OTHER
                               MOVE "a scale is 1, 2, 4 or 8" TO WHY
                               PERFORM GIVE-UP
                       END-EVALUATE
                   END-IF
               END-IF
               IF SRC(P:1) NOT = ")"
                   MOVE "a ) is missing" TO WHY
                   PERFORM GIVE-UP
               END-IF
               ADD 1 TO P
           END-IF.

       CHECK-AN-ADDRESS-REGISTER.
           IF R-SIZE NOT = 8
               MOVE "an address is made of 64-bit registers" TO WHY
               PERFORM GIVE-UP
           END-IF.

       TAKE-A-REGISTER.
           IF SRC(P:1) NOT = "%"
               MOVE "a register is missing" TO WHY
               PERFORM GIVE-UP
           END-IF
           ADD 1 TO P
           PERFORM TAKE-A-WORD
           MOVE 0 TO R-SIZE R-HIGH
           IF WORD-IN(1:1) = "r" AND WORD-IN(2:1) >= "0"
              AND WORD-IN(2:1) <= "9"
               PERFORM A-NUMBERED-REGISTER
           ELSE
               IF WORD-IN(1:3) = "xmm" AND W-LEN < 6
                   MOVE 3 TO I
                   PERFORM NUMBER-IN-THE-WORD
                   MOVE 16 TO R-SIZE
               ELSE
                   SEARCH ALL REGISTER-ROW
                       WHEN G-NAME(GX) = WORD-IN(1:4)
                           MOVE G-SIZE(GX) TO R-SIZE
                           MOVE G-NO(GX) TO R-NO
                   END-SEARCH
                   IF W-LEN > 4
                       MOVE 0 TO R-SIZE
                   END-IF
                   IF R-NO > 35 AND R-NO < 40
                       MOVE 1 TO R-HIGH
                       SUBTRACT 32 FROM R-NO
                   END-IF
               END-IF
           END-IF
           IF R-SIZE = 0 OR (R-NO > 15 AND R-NO NOT = 99)
               MOVE "there is no such register" TO WHY
               PERFORM GIVE-UP
           END-IF.

       A-NUMBERED-REGISTER.
           MOVE 1 TO I
           PERFORM NUMBER-IN-THE-WORD
           EVALUATE WORD-IN(I + 1:1)
               WHEN " " MOVE 8 TO R-SIZE
               WHEN "d" MOVE 4 TO R-SIZE
               WHEN "w" MOVE 2 TO R-SIZE
               WHEN "b" MOVE 1 TO R-SIZE
           END-EVALUATE
           IF R-NO < 8
               MOVE 0 TO R-SIZE
           END-IF.

      * The digits after the first I letters of WORD-IN.
       NUMBER-IN-THE-WORD.
           MOVE 0 TO R-NO
           PERFORM UNTIL WORD-IN(I + 1:1) < "0" OR
                         WORD-IN(I + 1:1) > "9"
               MOVE WORD-IN(I + 1:1) TO BYTE-X
               MOVE BYTE-N TO K
               COMPUTE R-NO = R-NO * 10 + K - 48
               ADD 1 TO I
           END-PERFORM.

      *----------------------------------------------------------------
      * Instructions
      *----------------------------------------------------------------
       DO-AN-INSTRUCTION.
           IF S NOT = 1
               MOVE "instructions go in .text" TO WHY
               PERFORM GIVE-UP
           END-IF
           MOVE 0 TO OP-CLASS SIZE-OF
           IF W-LEN < 11
               PERFORM FIND-THE-MNEMONIC
           END-IF
           IF OP-CLASS = 0 AND W-LEN > 1 AND W-LEN < 12
               EVALUATE WORD-IN(W-LEN:1)
                   WHEN "b" MOVE 1 TO SIZE-OF
                   WHEN "w" MOVE 2 TO SIZE-OF
                   WHEN "l" MOVE 4 TO SIZE-OF
                   WHEN "q" MOVE 8 TO SIZE-OF
               END-EVALUATE
               IF SIZE-OF > 0
                   MOVE " " TO WORD-IN(W-LEN:1)
                   PERFORM FIND-THE-MNEMONIC
               END-IF
           END-IF
           IF OP-CLASS = 0
               MOVE "this instruction is not one cobas knows" TO WHY
               PERFORM GIVE-UP
           END-IF
           MOVE 0 TO INS-LEN PREFIX TWO-BYTE CLEARS-32 NEEDS-REX REST
                     NO-REX IMM-SIZE FIELD
           IF OP-CLASS = 16
               MOVE OP-CODE TO BYTE-N
               PERFORM ADD-A-BYTE
               PERFORM PUT-THE-BYTES
               PERFORM SKIP-BLANKS
           ELSE
               PERFORM TAKE-THE-OPERANDS
               PERFORM ENCODE-IT
               PERFORM PUT-THE-BYTES
           END-IF.

       FIND-THE-MNEMONIC.
           SEARCH ALL MNEMONIC
               WHEN I-NAME(IX) = WORD-IN(1:10)
                   MOVE I-CLASS(IX) TO OP-CLASS
                   MOVE I-CODE(IX) TO OP-CODE
                   MOVE I-MORE(IX) TO OP-MORE
                   MOVE I-SIZE(IX) TO OP-SIZE
           END-SEARCH.

       ENCODE-IT.
      *    the size, from a register if the name doesn't say
           IF SIZE-OF = 0
               IF OPS-N > 0
                   IF O-KIND(OPS-N) = 1
                       MOVE O-SIZE(OPS-N) TO SIZE-OF
                   ELSE
                       IF O-KIND(1) = 1
                           MOVE O-SIZE(1) TO SIZE-OF
                       END-IF
                   END-IF
               END-IF
           ELSE
               IF OP-CLASS < 8 OR OP-CLASS = 19 OR OP-CLASS = 20
                   PERFORM CHECK-THE-SIZES
               END-IF
           END-IF
           EVALUATE OP-CLASS
               WHEN 1 PERFORM ENCODE-ARITHMETIC
               WHEN 2 PERFORM ENCODE-MOVE
               WHEN 3 PERFORM ENCODE-TEST
               WHEN 4 PERFORM ENCODE-EXCHANGE
               WHEN 5 PERFORM ENCODE-LEA
               WHEN 6 PERFORM ENCODE-ONE-OPERAND
               WHEN 7 PERFORM ENCODE-MULTIPLY
               WHEN 8 PERFORM ENCODE-SHIFT
               WHEN 9 PERFORM ENCODE-DOUBLE-SHIFT
               WHEN 10 PERFORM ENCODE-PUSH
               WHEN 11 PERFORM ENCODE-POP
               WHEN 12 PERFORM ENCODE-JUMP
               WHEN 13 PERFORM ENCODE-CALL
               WHEN 14 PERFORM ENCODE-FIXED
               WHEN 15 PERFORM ENCODE-STRING
               WHEN 17 PERFORM ENCODE-EXTEND
               WHEN 18 PERFORM ENCODE-SET
               WHEN 19 PERFORM ENCODE-REGISTER-FROM
               WHEN 20 PERFORM ENCODE-REGISTER-FROM
               WHEN 21 PERFORM ENCODE-SWAP
               WHEN 22 PERFORM ENCODE-BIT
               WHEN 23 PERFORM ENCODE-SIXTEEN
               WHEN 24 PERFORM ENCODE-MOVE-SIXTEEN
               WHEN 25 PERFORM ENCODE-MOVE-PART
               WHEN 26 PERFORM ENCODE-SIXTEEN
               WHEN 27 PERFORM ENCODE-SHUFFLE
               WHEN 28 PERFORM ENCODE-SHIFT-SIXTEEN
               WHEN 29 PERFORM ENCODE-MOVE-WIDE
               WHEN 30 PERFORM ENCODE-JUMP
           END-EVALUATE.

       CHECK-THE-SIZES.
           PERFORM VARYING I FROM 1 BY 1 UNTIL I > OPS-N
               IF O-KIND(I) = 1 AND O-SIZE(I) NOT = SIZE-OF
                   MOVE "the registers are of another size" TO WHY
                   PERFORM GIVE-UP
               END-IF
           END-PERFORM.

       WANT-A-SIZE.
           IF SIZE-OF = 0 OR SIZE-OF > 8
               MOVE "does it work on b, w, l or q?" TO WHY
               PERFORM GIVE-UP
           END-IF.

       WRONG-OPERANDS.
           MOVE "it doesn't take these operands" TO WHY
           PERFORM GIVE-UP.

       WANT-TWO.
           IF OPS-N NOT = 2 OR O-KIND(2) = 2
               PERFORM WRONG-OPERANDS
           END-IF.

      * add, cmp and the others: OP-CODE is the first of its six.
       ENCODE-ARITHMETIC.
           PERFORM WANT-TWO
           PERFORM WANT-A-SIZE
           EVALUATE TRUE
               WHEN O-KIND(1) = 2
                   PERFORM ARITHMETIC-WITH-A-NUMBER
               WHEN O-KIND(1) = 1
                   MOVE OP-CODE TO CODE-NO
                   MOVE 1 TO A
                   MOVE 2 TO M
                   PERFORM ENCODE-PAIR
               WHEN O-KIND(1) = 3 AND O-KIND(2) = 1
                   COMPUTE CODE-NO = OP-CODE + 2
                   MOVE 2 TO A
                   MOVE 1 TO M
                   PERFORM ENCODE-PAIR
               WHEN OTHER
                   PERFORM WRONG-OPERANDS
           END-EVALUATE.

       ARITHMETIC-WITH-A-NUMBER.
           PERFORM SIZE-THE-NUMBER
           MOVE 2 TO M
           EVALUATE TRUE
               WHEN IMM-SIZE = 1 AND SIZE-OF > 1
                   MOVE 131 TO CODE-NO
                   MOVE OP-MORE TO FIELD
                   PERFORM ENCODE-GROUP
               WHEN O-KIND(2) = 1 AND O-REG(2) = 0 AND O-HIGH(2) = 0
                   COMPUTE CODE-NO = OP-CODE + 4
                   PERFORM ENCODE-WITH-RAX
               WHEN OTHER
                   MOVE 128 TO CODE-NO
                   IF SIZE-OF > 1
                       MOVE 129 TO CODE-NO
                   END-IF
                   MOVE OP-MORE TO FIELD
                   PERFORM ENCODE-GROUP
           END-EVALUATE.

      * IMM-SIZE for operand 1: 1 if a byte with its sign is enough.
       SIZE-THE-NUMBER.
           PERFORM WHOLE-NUMBER
           IF O-NAME(1) = 0 AND O-VALUE(1) >= -128
              AND O-VALUE(1) < 128
               MOVE 1 TO IMM-SIZE
           END-IF.

      * IMM-SIZE for operand 1, as wide as the operation (at most 4).
      * A number like 0xffffffff is -1 to an instruction of its size.
       WHOLE-NUMBER.
           MOVE SIZE-OF TO IMM-SIZE
           IF IMM-SIZE = 8
               MOVE 4 TO IMM-SIZE
               IF O-WIDE(1) = 1 OR O-VALUE(1) > 2147483647
                   MOVE "this number needs movabsq" TO WHY
                   PERFORM GIVE-UP
               END-IF
           END-IF
           IF SIZE-OF = 4
               IF O-WIDE(1) = 1
                   MOVE "this number is too big" TO WHY
                   PERFORM GIVE-UP
               END-IF
               IF O-VALUE(1) > 2147483647
                   SUBTRACT 4294967296 FROM O-VALUE(1)
               END-IF
           END-IF
           IF SIZE-OF = 2
               IF O-VALUE(1) > 65535 OR O-VALUE(1) < -32768
                   MOVE "this number is too big" TO WHY
                   PERFORM GIVE-UP
               END-IF
               IF O-VALUE(1) > 32767
                   SUBTRACT 65536 FROM O-VALUE(1)
               END-IF
           END-IF
           IF SIZE-OF = 1
               IF O-VALUE(1) > 255 OR O-VALUE(1) < -128
                   MOVE "this number is too big" TO WHY
                   PERFORM GIVE-UP
               END-IF
           END-IF.

       ENCODE-MOVE.
           PERFORM WANT-TWO
           EVALUATE TRUE
               WHEN O-KIND(1) = 4 OR O-KIND(2) = 4
                   PERFORM ENCODE-MOVE-PART
               WHEN O-KIND(1) = 2
                   PERFORM WANT-A-SIZE
                   PERFORM MOVE-A-NUMBER
               WHEN O-KIND(1) = 1
                   PERFORM WANT-A-SIZE
                   MOVE 136 TO CODE-NO
                   MOVE 1 TO A
                   MOVE 2 TO M
                   PERFORM ENCODE-PAIR
               WHEN O-KIND(1) = 3 AND O-KIND(2) = 1
                   PERFORM WANT-A-SIZE
                   MOVE 138 TO CODE-NO
                   MOVE 2 TO A
                   MOVE 1 TO M
                   PERFORM ENCODE-PAIR
               WHEN OTHER
                   PERFORM WRONG-OPERANDS
           END-EVALUATE.

       MOVE-A-NUMBER.
           MOVE 2 TO M
           IF SIZE-OF = 8 AND O-KIND(2) = 1 AND
              (O-WIDE(1) = 1 OR O-VALUE(1) > 2147483647)
               PERFORM ENCODE-MOVE-WIDE
           ELSE
               PERFORM WHOLE-NUMBER
               IF O-KIND(2) = 1 AND SIZE-OF < 8
      *            b0 and b8, with the register in the opcode
                   MOVE 176 TO CODE-NO
                   IF SIZE-OF > 1
                       MOVE 184 TO CODE-NO
                   END-IF
                   PERFORM ENCODE-SHORT-FORM
                   PERFORM ADD-THE-NUMBER
               ELSE
                   MOVE 198 TO CODE-NO
                   IF SIZE-OF > 1
                       MOVE 199 TO CODE-NO
                   END-IF
                   MOVE 0 TO FIELD
                   PERFORM ENCODE-GROUP
               END-IF
           END-IF.

       ENCODE-MOVE-WIDE.
           IF OPS-N NOT = 2 OR O-KIND(1) NOT = 2 OR O-KIND(2) NOT = 1
              OR O-SIZE(2) NOT = 8
               PERFORM WRONG-OPERANDS
           END-IF
           MOVE 8 TO SIZE-OF
           MOVE 8 TO IMM-SIZE
           MOVE 2 TO M
           MOVE 184 TO CODE-NO
           PERFORM ENCODE-SHORT-FORM
           PERFORM ADD-THE-NUMBER.

       ENCODE-TEST.
           PERFORM WANT-TWO
           PERFORM WANT-A-SIZE
           MOVE 2 TO M
           EVALUATE TRUE
               WHEN O-KIND(1) = 2
                   PERFORM WHOLE-NUMBER
                   IF O-KIND(2) = 1 AND O-REG(2) = 0
                      AND O-HIGH(2) = 0
                       MOVE 168 TO CODE-NO
                       PERFORM ENCODE-WITH-RAX
                   ELSE
                       MOVE 246 TO CODE-NO
                       IF SIZE-OF > 1
                           MOVE 247 TO CODE-NO
                       END-IF
                       MOVE 0 TO FIELD
                       PERFORM ENCODE-GROUP
                   END-IF
               WHEN O-KIND(1) = 1
                   MOVE 132 TO CODE-NO
                   MOVE 1 TO A
                   PERFORM ENCODE-PAIR
               WHEN O-KIND(1) = 3 AND O-KIND(2) = 1
                   MOVE 132 TO CODE-NO
                   MOVE 2 TO A
                   MOVE 1 TO M
                   PERFORM ENCODE-PAIR
               WHEN OTHER
                   PERFORM WRONG-OPERANDS
           END-EVALUATE.

       ENCODE-EXCHANGE.
           PERFORM WANT-TWO
           PERFORM WANT-A-SIZE
           MOVE 134 TO CODE-NO
      *    with itself: nothing in 64 bits, but 32 clear the rest
           IF O-REG(1) = 0 AND O-REG(2) = 0 AND O-KIND(1) = 1
              AND O-KIND(2) = 1 AND SIZE-OF = 8
               MOVE 4 TO SIZE-OF
           ELSE
               IF O-REG(1) = 0 AND O-REG(2) = 0 AND SIZE-OF = 4
                   MOVE 1 TO CLEARS-32
               END-IF
           END-IF
           EVALUATE TRUE
               WHEN O-KIND(1) = 1 AND O-KIND(2) = 1 AND SIZE-OF > 1
                    AND O-REG(1) = 0 AND CLEARS-32 = 0
                   MOVE 2 TO M
                   MOVE 144 TO CODE-NO
                   PERFORM ENCODE-SHORT-FORM
               WHEN O-KIND(1) = 1 AND O-KIND(2) = 1 AND SIZE-OF > 1
                    AND O-REG(2) = 0 AND CLEARS-32 = 0
                   MOVE 1 TO M
                   MOVE 144 TO CODE-NO
                   PERFORM ENCODE-SHORT-FORM
               WHEN O-KIND(1) = 1
                   MOVE 1 TO A
                   MOVE 2 TO M
                   PERFORM ENCODE-PAIR
               WHEN O-KIND(1) = 3 AND O-KIND(2) = 1
                   MOVE 2 TO A
                   MOVE 1 TO M
                   PERFORM ENCODE-PAIR
               WHEN OTHER
                   PERFORM WRONG-OPERANDS
           END-EVALUATE.

       ENCODE-LEA.
           PERFORM WANT-TWO
           IF O-KIND(1) NOT = 3 OR O-KIND(2) NOT = 1 OR SIZE-OF = 1
               PERFORM WRONG-OPERANDS
           END-IF
           MOVE 141 TO CODE-NO
           PERFORM FIRST-INTO-SECOND.

      * inc, dec, not, neg, mul, div and idiv
       ENCODE-ONE-OPERAND.
           IF OPS-N NOT = 1 OR O-KIND(1) = 2 OR O-KIND(1) = 4
               PERFORM WRONG-OPERANDS
           END-IF
           PERFORM WANT-A-SIZE
           MOVE 1 TO M
           MOVE OP-CODE TO CODE-NO
           IF SIZE-OF > 1
               ADD 1 TO CODE-NO
           END-IF
           MOVE OP-MORE TO FIELD
           PERFORM ENCODE-GROUP.

       ENCODE-MULTIPLY.
           EVALUATE TRUE
               WHEN OPS-N = 1
                   PERFORM ENCODE-ONE-OPERAND
               WHEN O-KIND(1) = 2
                   IF OPS-N = 2
                       MOVE OPERAND(2) TO OPERAND(3)
                   END-IF
                   IF O-KIND(3) NOT = 1 OR SIZE-OF = 1
                       PERFORM WRONG-OPERANDS
                   END-IF
                   PERFORM SIZE-THE-NUMBER
                   MOVE 105 TO CODE-NO
                   IF IMM-SIZE = 1
                       MOVE 107 TO CODE-NO
                   END-IF
                   MOVE 2 TO M
                   MOVE O-REG(3) TO FIELD
                   PERFORM ENCODE-GROUP
               WHEN OTHER
                   IF OPS-N NOT = 2 OR O-KIND(2) NOT = 1
                      OR SIZE-OF = 1
                       PERFORM WRONG-OPERANDS
                   END-IF
                   MOVE 1 TO TWO-BYTE
                   MOVE 175 TO CODE-NO
                   PERFORM FIRST-INTO-SECOND
           END-EVALUATE.

       ENCODE-SHIFT.
           MOVE OP-MORE TO FIELD
           MOVE OPS-N TO M
           IF OPS-N = 0 OR OPS-N = 3 OR O-KIND(M) = 2
               PERFORM WRONG-OPERANDS
           END-IF
           PERFORM WANT-A-SIZE
           EVALUATE TRUE
               WHEN OPS-N = 1
                   MOVE 208 TO CODE-NO
               WHEN O-KIND(1) = 1
                   IF O-REG(1) NOT = 1 OR O-SIZE(1) NOT = 1
                       PERFORM WRONG-OPERANDS
                   END-IF
                   MOVE 210 TO CODE-NO
               WHEN O-VALUE(1) = 1 AND O-NAME(1) = 0
                   MOVE 208 TO CODE-NO
               WHEN OTHER
                   MOVE 192 TO CODE-NO
                   MOVE 1 TO IMM-SIZE
           END-EVALUATE
           IF SIZE-OF > 1
               ADD 1 TO CODE-NO
           END-IF
           PERFORM ENCODE-GROUP.

       ENCODE-DOUBLE-SHIFT.
           IF OPS-N NOT = 3 OR O-KIND(2) NOT = 1
               PERFORM WRONG-OPERANDS
           END-IF
           PERFORM WANT-A-SIZE
           MOVE 1 TO TWO-BYTE
           MOVE OP-CODE TO CODE-NO
           IF O-KIND(1) = 1
               ADD 1 TO CODE-NO
           ELSE
               MOVE 1 TO IMM-SIZE
           END-IF
           MOVE O-REG(2) TO FIELD
           MOVE 3 TO M
           PERFORM ENCODE-GROUP.

       ENCODE-PUSH.
           IF OPS-N NOT = 1
               PERFORM WRONG-OPERANDS
           END-IF
           MOVE 1 TO M
           EVALUATE O-KIND(1)
               WHEN 1
                   MOVE 4 TO SIZE-OF
                   MOVE 80 TO CODE-NO
                   PERFORM ENCODE-SHORT-FORM
               WHEN 2
                   MOVE 8 TO SIZE-OF
                   PERFORM SIZE-THE-NUMBER
                   MOVE 104 TO BYTE-N
                   IF IMM-SIZE = 1
                       MOVE 106 TO BYTE-N
                   END-IF
                   PERFORM ADD-A-BYTE
                   PERFORM ADD-THE-NUMBER
               WHEN 3
                   MOVE 4 TO SIZE-OF
                   MOVE 255 TO CODE-NO
                   MOVE 6 TO FIELD
                   PERFORM ENCODE-GROUP
               WHEN OTHER
                   PERFORM WRONG-OPERANDS
           END-EVALUATE.

       ENCODE-POP.
           MOVE 1 TO M
           IF OPS-N NOT = 1 OR (O-KIND(1) NOT = 1 AND
              O-KIND(1) NOT = 3)
               PERFORM WRONG-OPERANDS
           END-IF
           MOVE 4 TO SIZE-OF
           IF O-KIND(1) = 1
               MOVE 88 TO CODE-NO
               PERFORM ENCODE-SHORT-FORM
           ELSE
               MOVE 143 TO CODE-NO
               MOVE 0 TO FIELD
               PERFORM ENCODE-GROUP
           END-IF.

      * A jump to a name waits in its table until its size is known.
       ENCODE-JUMP.
           IF OPS-N NOT = 1
               PERFORM WRONG-OPERANDS
           END-IF
           IF O-STAR(1) = 1
               IF OP-CODE NOT = 235
                   PERFORM WRONG-OPERANDS
               END-IF
               MOVE 4 TO FIELD
               PERFORM ENCODE-INDIRECT
           ELSE
               IF O-KIND(1) NOT = 3 OR O-NAME(1) = 0
                  OR O-BASE(1) NOT = -1 OR O-INDEX(1) NOT = -1
                   PERFORM WRONG-OPERANDS
               END-IF
               IF JUMPS-N >= MOST-JUMPS
                   MOVE "too many jumps" TO WHY
                   PERFORM GIVE-UP
               END-IF
               ADD 1 TO JUMPS-N
               MOVE O-NAME(1) TO J-NAME(JUMPS-N)
               MOVE O-VALUE(1) TO J-ADD(JUMPS-N)
               MOVE S-LEN(1) TO J-AT(JUMPS-N)
               MOVE OP-CODE TO J-CODE(JUMPS-N)
               MOVE 2 TO J-SIZE(JUMPS-N)
               MOVE LINE-NO TO J-LINE(JUMPS-N)
           END-IF.

       ENCODE-CALL.
           IF OPS-N NOT = 1
               PERFORM WRONG-OPERANDS
           END-IF
           IF O-STAR(1) = 1
               MOVE 2 TO FIELD
               PERFORM ENCODE-INDIRECT
           ELSE
               IF O-KIND(1) NOT = 3 OR O-NAME(1) = 0
                   PERFORM WRONG-OPERANDS
               END-IF
               MOVE 232 TO BYTE-N
               PERFORM ADD-A-BYTE
               MOVE O-NAME(1) TO NAME-NO
               MOVE O-VALUE(1) TO N
               MOVE 1 TO K
               PERFORM ADD-A-FIX
               MOVE 0 TO WORD-N
               PERFORM ADD-A-WORD
           END-IF.

       ENCODE-INDIRECT.
           MOVE 1 TO M
           MOVE 4 TO SIZE-OF
           MOVE 255 TO CODE-NO
           PERFORM ENCODE-GROUP.

       ENCODE-FIXED.
           IF OPS-N NOT = 0
               PERFORM WRONG-OPERANDS
           END-IF
           EVALUATE OP-MORE
               WHEN 1
                   MOVE 102 TO BYTE-N
                   PERFORM ADD-A-BYTE
               WHEN 2
                   MOVE 72 TO BYTE-N
                   PERFORM ADD-A-BYTE
               WHEN 3
                   MOVE 15 TO BYTE-N
                   PERFORM ADD-A-BYTE
           END-EVALUATE
           MOVE OP-CODE TO BYTE-N
           PERFORM ADD-A-BYTE.

       ENCODE-STRING.
           PERFORM WANT-A-SIZE
           IF SIZE-OF = 2
               MOVE 102 TO BYTE-N
               PERFORM ADD-A-BYTE
           END-IF
           IF SIZE-OF = 8
               MOVE 72 TO BYTE-N
               PERFORM ADD-A-BYTE
           END-IF
           MOVE OP-CODE TO BYTE-N
           IF SIZE-OF > 1
               ADD 1 TO BYTE-N
           END-IF
           PERFORM ADD-A-BYTE.

       ENCODE-EXTEND.
           PERFORM WANT-TWO
           IF O-KIND(2) NOT = 1 OR O-SIZE(2) NOT = OP-SIZE OR
              (O-KIND(1) = 1 AND O-SIZE(1) NOT = OP-MORE)
               PERFORM WRONG-OPERANDS
           END-IF
           MOVE OP-SIZE TO SIZE-OF
           MOVE OP-CODE TO CODE-NO
           IF CODE-NO NOT = 99
               MOVE 1 TO TWO-BYTE
           END-IF
           PERFORM FIRST-INTO-SECOND.

       ENCODE-SET.
           IF OPS-N NOT = 1 OR (O-KIND(1) = 1 AND O-SIZE(1) NOT = 1)
               PERFORM WRONG-OPERANDS
           END-IF
           MOVE 1 TO SIZE-OF
           MOVE 1 TO M
           MOVE 1 TO TWO-BYTE
           MOVE OP-CODE TO CODE-NO
           MOVE 0 TO FIELD
           PERFORM ENCODE-GROUP.

      * cmov, bsf and their like: 0f, then the opcode
       ENCODE-REGISTER-FROM.
           PERFORM WANT-TWO
           IF O-KIND(2) NOT = 1 OR SIZE-OF = 1
               PERFORM WRONG-OPERANDS
           END-IF
           MOVE 1 TO TWO-BYTE
           MOVE OP-CODE TO CODE-NO
           MOVE OP-MORE TO PREFIX
           PERFORM FIRST-INTO-SECOND.

       ENCODE-SWAP.
           IF OPS-N NOT = 1 OR O-KIND(1) NOT = 1 OR SIZE-OF < 4
               PERFORM WRONG-OPERANDS
           END-IF
           MOVE 1 TO M
           MOVE 1 TO TWO-BYTE
           MOVE 200 TO CODE-NO
           PERFORM ENCODE-SHORT-FORM.

       ENCODE-BIT.
           PERFORM WANT-TWO
           PERFORM WANT-A-SIZE
           MOVE 1 TO TWO-BYTE
           MOVE 2 TO M
           IF O-KIND(1) = 2
               MOVE 186 TO CODE-NO
               MOVE OP-MORE TO FIELD
               MOVE 1 TO IMM-SIZE
           ELSE
               MOVE OP-CODE TO CODE-NO
               MOVE O-REG(1) TO FIELD
           END-IF
           PERFORM ENCODE-GROUP.

      *----------------------------------------------------------------
      * Sixteen bytes at a time
      *----------------------------------------------------------------
       ENCODE-SIXTEEN.
           IF OPS-N NOT = 2 OR O-KIND(1) < 3 OR O-KIND(2) = 2
               PERFORM WRONG-OPERANDS
           END-IF
           MOVE 102 TO PREFIX
           MOVE 1 TO TWO-BYTE
           MOVE 4 TO SIZE-OF
           MOVE OP-CODE TO CODE-NO
           PERFORM FIRST-INTO-SECOND.

       ENCODE-MOVE-SIXTEEN.
           MOVE OP-MORE TO PREFIX
           IF OP-CODE = 111 AND OP-MORE = 102 OR OP-CODE NOT = 111
               CONTINUE
           END-IF
           MOVE 1 TO TWO-BYTE
           MOVE 4 TO SIZE-OF
           EVALUATE TRUE
               WHEN OPS-N NOT = 2
                   PERFORM WRONG-OPERANDS
               WHEN O-KIND(2) = 4 AND O-KIND(1) > 2
                   MOVE OP-CODE TO CODE-NO
                   PERFORM FIRST-INTO-SECOND
               WHEN O-KIND(1) = 4 AND O-KIND(2) = 3
                   MOVE OP-SIZE TO CODE-NO
                   MOVE 2 TO M
                   MOVE O-REG(1) TO FIELD
                   PERFORM ENCODE-GROUP
               WHEN OTHER
                   PERFORM WRONG-OPERANDS
           END-EVALUATE.

      * movd and movq between the two kinds of register, and memory
       ENCODE-MOVE-PART.
           PERFORM WANT-TWO
           MOVE 1 TO TWO-BYTE
           MOVE 102 TO PREFIX
           IF OP-CLASS = 25
               MOVE 4 TO SIZE-OF
           END-IF
           EVALUATE TRUE
               WHEN O-KIND(1) = 1 AND O-KIND(2) = 4
                   MOVE O-SIZE(1) TO SIZE-OF
                   MOVE 110 TO CODE-NO
                   PERFORM FIRST-INTO-SECOND
               WHEN O-KIND(1) = 4 AND O-KIND(2) = 1
                   MOVE O-SIZE(2) TO SIZE-OF
                   MOVE 126 TO CODE-NO
                   MOVE 2 TO M
                   MOVE O-REG(1) TO FIELD
                   PERFORM ENCODE-GROUP
               WHEN O-KIND(2) = 4 AND OP-CLASS = 25
                   MOVE 110 TO CODE-NO
                   PERFORM FIRST-INTO-SECOND
               WHEN O-KIND(1) = 4 AND OP-CLASS = 25
                   MOVE 126 TO CODE-NO
                   MOVE 2 TO M
                   MOVE O-REG(1) TO FIELD
                   PERFORM ENCODE-GROUP
               WHEN O-KIND(2) = 4 AND O-KIND(1) > 2
                   MOVE 243 TO PREFIX
                   MOVE 4 TO SIZE-OF
                   MOVE 126 TO CODE-NO
                   PERFORM FIRST-INTO-SECOND
               WHEN O-KIND(1) = 4
                   MOVE 4 TO SIZE-OF
                   MOVE 214 TO CODE-NO
                   MOVE 2 TO M
                   MOVE O-REG(1) TO FIELD
                   PERFORM ENCODE-GROUP
               WHEN OTHER
                   PERFORM WRONG-OPERANDS
           END-EVALUATE.

       ENCODE-SHUFFLE.
           IF OPS-N NOT = 3 OR O-KIND(1) NOT = 2 OR O-KIND(3) NOT = 4
               PERFORM WRONG-OPERANDS
           END-IF
           MOVE 102 TO PREFIX
           MOVE 1 TO TWO-BYTE
           MOVE 4 TO SIZE-OF
           MOVE 1 TO IMM-SIZE
           MOVE OP-CODE TO CODE-NO
           MOVE O-REG(3) TO FIELD
           MOVE 2 TO M
           PERFORM ENCODE-GROUP.

       ENCODE-SHIFT-SIXTEEN.
           IF OPS-N NOT = 2 OR O-KIND(1) NOT = 2 OR O-KIND(2) NOT = 4
               PERFORM WRONG-OPERANDS
           END-IF
           MOVE 102 TO PREFIX
           MOVE 1 TO TWO-BYTE
           MOVE 4 TO SIZE-OF
           MOVE 1 TO IMM-SIZE
           MOVE OP-CODE TO CODE-NO
           MOVE OP-MORE TO FIELD
           MOVE 2 TO M
           PERFORM ENCODE-GROUP.

      *----------------------------------------------------------------
      * The parts of an instruction, in their order: prefix, REX,
      * opcode, ModRM, SIB, displacement, number
      *----------------------------------------------------------------
      * The register is operand 2, the other place operand 1.
       FIRST-INTO-SECOND.
           MOVE O-REG(2) TO FIELD
           MOVE 1 TO M
           PERFORM ENCODE-GROUP.

      * Operand A is a register and operand M anything. CODE-NO is
      * the opcode for bytes, and the next one is for the others.
       ENCODE-PAIR.
           IF O-KIND(A) NOT = 1 OR O-KIND(M) = 4 OR O-KIND(M) = 2
               PERFORM WRONG-OPERANDS
           END-IF
           MOVE O-REG(A) TO FIELD
           IF SIZE-OF > 1
               ADD 1 TO CODE-NO
           END-IF
           PERFORM NOTE-A-BYTE-REGISTER
           PERFORM ENCODE-GROUP.

      * %sil and its like need a REX prefix; %ah and its can't have it
       NOTE-A-BYTE-REGISTER.
           IF O-KIND(A) = 1 AND O-SIZE(A) = 1
               IF O-HIGH(A) = 1
                   MOVE 1 TO NO-REX
               ELSE
                   IF O-REG(A) > 3
                       MOVE 1 TO NEEDS-REX
                   END-IF
               END-IF
           END-IF.

      * CODE-NO, with FIELD in the middle of ModRM and operand M in
      * the rest, and IMM-SIZE bytes of operand 1 if there is a number
       ENCODE-GROUP.
           PERFORM START-THE-CODE
           MOVE CODE-NO TO BYTE-N
           PERFORM ADD-A-BYTE
           MOVE IMM-SIZE TO REST
           PERFORM ADD-THE-PLACE
           IF IMM-SIZE > 0
               MOVE 0 TO REST
               PERFORM ADD-THE-NUMBER
           END-IF.

      * The register of operand M in the opcode's low three bits
       ENCODE-SHORT-FORM.
           MOVE 0 TO FIELD
           PERFORM START-THE-CODE
           COMPUTE BYTE-N = CODE-NO + FUNCTION MOD(O-REG(M), 8)
           PERFORM ADD-A-BYTE.

      * With %al, %ax, %eax or %rax there is no ModRM
       ENCODE-WITH-RAX.
           IF SIZE-OF > 1
               ADD 1 TO CODE-NO
           END-IF
           MOVE 0 TO FIELD
           PERFORM START-THE-CODE
           MOVE CODE-NO TO BYTE-N
           PERFORM ADD-A-BYTE
           PERFORM ADD-THE-NUMBER.

       START-THE-CODE.
           IF SIZE-OF = 2
               MOVE 102 TO BYTE-N
               PERFORM ADD-A-BYTE
           END-IF
           IF PREFIX > 0
               MOVE PREFIX TO BYTE-N
               PERFORM ADD-A-BYTE
           END-IF
           MOVE M TO A
           PERFORM NOTE-A-BYTE-REGISTER
           MOVE 0 TO REX
           IF SIZE-OF = 8
               ADD 8 TO REX
           END-IF
           IF FIELD > 7
               ADD 4 TO REX
               SUBTRACT 8 FROM FIELD
           END-IF
           IF O-KIND(M) = 3
               IF O-INDEX(M) > 7
                   ADD 2 TO REX
               END-IF
               IF O-BASE(M) > 7 AND O-BASE(M) < 16
                   ADD 1 TO REX
               END-IF
           ELSE
               IF O-REG(M) > 7
                   ADD 1 TO REX
               END-IF
           END-IF
           IF REX > 0 OR NEEDS-REX > 0
               IF NO-REX > 0
                   MOVE "%ah and its like can't go with that" TO WHY
                   PERFORM GIVE-UP
               END-IF
               COMPUTE BYTE-N = 64 + REX
               PERFORM ADD-A-BYTE
           END-IF
           IF TWO-BYTE = 1
               MOVE 15 TO BYTE-N
               PERFORM ADD-A-BYTE
           END-IF.

      * ModRM, SIB and the displacement for operand M
       ADD-THE-PLACE.
           EVALUATE TRUE
               WHEN O-KIND(M) NOT = 3
                   COMPUTE BYTE-N = 192 + FIELD * 8
                                  + FUNCTION MOD(O-REG(M), 8)
                   PERFORM ADD-A-BYTE
               WHEN O-BASE(M) = 99
                   COMPUTE BYTE-N = FIELD * 8 + 5
                   PERFORM ADD-A-BYTE
                   MOVE 1 TO K
                   PERFORM ADD-THE-DISPLACEMENT
               WHEN O-BASE(M) = -1
      *            no base: SIB says so, and four bytes follow
                   COMPUTE BYTE-N = FIELD * 8 + 4
                   PERFORM ADD-A-BYTE
                   IF O-INDEX(M) = -1
                       MOVE 37 TO BYTE-N
                   ELSE
                       COMPUTE BYTE-N = O-SCALE(M) * 64 + 5
                              + FUNCTION MOD(O-INDEX(M), 8) * 8
                   END-IF
                   PERFORM ADD-A-BYTE
                   MOVE 2 TO K
                   PERFORM ADD-THE-DISPLACEMENT
               WHEN OTHER
                   PERFORM ADD-A-BASED-PLACE
           END-EVALUATE.

       ADD-A-BASED-PLACE.
           COMPUTE LOW-3 = FUNCTION MOD(O-BASE(M), 8)
      *    REACH: 0 no displacement, 1 a byte, 2 four bytes
           MOVE 2 TO REACH
           IF O-NAME(M) = 0
               IF O-VALUE(M) = 0 AND LOW-3 NOT = 5
                   MOVE 0 TO REACH
               ELSE
                   IF O-VALUE(M) >= -128 AND O-VALUE(M) < 128
                       MOVE 1 TO REACH
                   END-IF
               END-IF
           END-IF
           IF O-INDEX(M) = -1 AND LOW-3 NOT = 4
               COMPUTE BYTE-N = REACH * 64 + FIELD * 8 + LOW-3
               PERFORM ADD-A-BYTE
           ELSE
               COMPUTE BYTE-N = REACH * 64 + FIELD * 8 + 4
               PERFORM ADD-A-BYTE
               IF O-INDEX(M) = -1
                   MOVE 36 TO BYTE-N
               ELSE
                   COMPUTE BYTE-N = O-SCALE(M) * 64 + LOW-3
                          + FUNCTION MOD(O-INDEX(M), 8) * 8
               END-IF
               PERFORM ADD-A-BYTE
           END-IF
           EVALUATE REACH
               WHEN 1
                   MOVE O-VALUE(M) TO WORD-N
                   MOVE WORD-X(1:1) TO BYTE-X
                   PERFORM ADD-A-BYTE
               WHEN 2
                   MOVE 2 TO K
                   PERFORM ADD-THE-DISPLACEMENT
           END-EVALUATE.

      * Four bytes: a number, or a name's address, of kind K
       ADD-THE-DISPLACEMENT.
           IF O-NAME(M) = 0
               IF K = 1
                   MOVE "a name goes before (%rip)" TO WHY
                   PERFORM GIVE-UP
               END-IF
               MOVE O-VALUE(M) TO WORD-N
           ELSE
               MOVE O-NAME(M) TO NAME-NO
               MOVE O-VALUE(M) TO N
               PERFORM ADD-A-FIX
               MOVE 0 TO WORD-N
           END-IF
           PERFORM ADD-A-WORD.

       ADD-THE-NUMBER.
           MOVE O-NAME(1) TO E-NAME
           MOVE O-VALUE(1) TO E-VALUE
           MOVE O-WIDE(1) TO E-WIDE
           MOVE O-BIG(1) TO BIG-X
           PERFORM PUT-AN-EXPRESSION.

       ADD-A-BYTE.
           ADD 1 TO INS-LEN
           MOVE BYTE-X TO INS(INS-LEN:1).

       ADD-A-WORD.
           MOVE WORD-X TO INS(INS-LEN + 1:4)
           ADD 4 TO INS-LEN.

      *----------------------------------------------------------------
      * Jumps: two bytes if they go less than 128 away
      *----------------------------------------------------------------
       FIT-THE-JUMPS.
           PERFORM VARYING K FROM 1 BY 1 UNTIL K > JUMPS-N
               MOVE J-NAME(K) TO NAME-NO
               IF N-SECTION(NAME-NO) NOT = 1
                   MOVE J-LINE(K) TO LINE-NO
                   PERFORM NO-SUCH-NAME
               END-IF
           END-PERFORM
           MOVE 1 TO GREW
           PERFORM UNTIL GREW = 0
               MOVE 0 TO GREW
               PERFORM ADD-UP-THE-JUMPS
               PERFORM VARYING K FROM 1 BY 1 UNTIL K > JUMPS-N
                   IF J-SIZE(K) = 2
                       PERFORM HOW-FAR-IT-GOES
                       IF FAR < -128 OR FAR > 127
                           PERFORM LENGTHEN-IT
                       END-IF
                   END-IF
               END-PERFORM
           END-PERFORM.

       ADD-UP-THE-JUMPS.
           MOVE 0 TO N
           PERFORM VARYING K FROM 1 BY 1 UNTIL K > JUMPS-N
               MOVE N TO J-BEFORE(K)
               ADD J-SIZE(K) TO N
           END-PERFORM
           MOVE N TO J-BEFORE(JUMPS-N + 1).

      * FAR: from the end of jump K to where it goes
       HOW-FAR-IT-GOES.
           MOVE J-NAME(K) TO T
           COMPUTE FAR = N-AT(T) + J-BEFORE(N-JUMPS(T) + 1) + J-ADD(K)
                       - J-AT(K) - J-BEFORE(K) - J-SIZE(K).

       LENGTHEN-IT.
           EVALUATE J-CODE(K)
               WHEN 235
                   MOVE 5 TO J-SIZE(K)
               WHEN 227
                   MOVE J-LINE(K) TO LINE-NO
                   MOVE "jrcxz doesn't reach that far" TO WHY
                   PERFORM GIVE-UP
               WHEN OTHER
                   MOVE 6 TO J-SIZE(K)
           END-EVALUATE
           MOVE 1 TO GREW.

       NO-SUCH-NAME.
           MOVE SPACES TO WHY
           IF N-LEN(NAME-NO) = 0
               MOVE "there is no such label after this" TO WHY
           ELSE
               MOVE N-LEN(NAME-NO) TO T
               IF T > 40
                   MOVE 40 TO T
               END-IF
               STRING "there is no " DELIMITED BY SIZE
                      SRC(N-FROM(NAME-NO):T) DELIMITED BY SIZE
                      INTO WHY
           END-IF
           PERFORM GIVE-UP.

      *----------------------------------------------------------------
      * Addresses, as GNU ld gives them: each part on its own pages,
      * from 0x401000, and the data as far into its page as the file
      *----------------------------------------------------------------
       LAY-OUT.
           COMPUTE S-SIZE(1) = S-LEN(1) + J-BEFORE(JUMPS-N + 1)
           MOVE 4198400 TO S-AT(1)
           COMPUTE AT-1 = S-AT(1) + S-SIZE(1)
           MOVE S-LEN(2) TO S-SIZE(2)
           COMPUTE N = FUNCTION MOD(AT-1, 4096)
           IF N > 0
               COMPUTE AT-1 = AT-1 + 4096 - N
           END-IF
           MOVE AT-1 TO S-AT(2)
           ADD S-SIZE(2) TO AT-1
      *    the next page, but as far into it
           COMPUTE N = FUNCTION MOD(AT-1, 4096)
           IF N > 0
               ADD 4096 TO AT-1
           END-IF
           MOVE AT-1 TO B
           PERFORM PLACE-THE-DATA
      *    or at its beginning, if that saves a page
           COMPUTE A = FUNCTION MOD(AT-1, 4096)
           IF N > 0 AND A > 0 AND A <= N
              AND AT-1 - A > B - N
               COMPUTE AT-1 = B - N
               PERFORM PLACE-THE-DATA
           END-IF
      *    where in the file: the next place as far into its page
           MOVE 4096 TO S-FILE(1)
           COMPUTE T = 4096 + S-SIZE(1)
           PERFORM VARYING K FROM 2 BY 1 UNTIL K > 3
               COMPUTE N = FUNCTION MOD(S-AT(K), 4096)
               IF S-SIZE(K) > 0
                   COMPUTE A = FUNCTION MOD(T, 4096)
                   IF A > N
                       ADD 4096 TO N
                   END-IF
                   COMPUTE N = T + N - A
                   COMPUTE T = N + S-SIZE(K)
               END-IF
               MOVE N TO S-FILE(K)
           END-PERFORM.

       PLACE-THE-DATA.
           PERFORM VARYING K FROM 3 BY 1 UNTIL K > 4
               MOVE S-LEN(K) TO S-SIZE(K)
               COMPUTE T = FUNCTION MOD(AT-1, S-ALIGN(K))
               IF T > 0
                   COMPUTE AT-1 = AT-1 + S-ALIGN(K) - T
               END-IF
               MOVE AT-1 TO S-AT(K)
               ADD S-SIZE(K) TO AT-1
           END-PERFORM
      *    the empty room ends at a multiple of eight
           COMPUTE T = FUNCTION MOD(AT-1, 8)
           IF T > 0 AND S-SIZE(4) > 0
               COMPUTE T = 8 - T
               ADD T TO AT-1 S-SIZE(4)
           END-IF.

      * AT-1: the address of NAME-NO
       ADDRESS-OF-A-NAME.
           EVALUATE N-SECTION(NAME-NO)
               WHEN 0
                   PERFORM NO-SUCH-NAME
               WHEN 1
                   COMPUTE AT-1 = S-AT(1) + N-AT(NAME-NO)
                           + J-BEFORE(N-JUMPS(NAME-NO) + 1)
               WHEN 5
                   MOVE N-AT(NAME-NO) TO AT-1
               WHEN OTHER
                   COMPUTE AT-1 = S-AT(N-SECTION(NAME-NO))
                                + N-AT(NAME-NO)
           END-EVALUATE.

       FIX-UP.
           PERFORM VARYING I FROM 1 BY 1 UNTIL I > FIXES-N
               MOVE X-LINE(I) TO LINE-NO
               MOVE X-NAME(I) TO NAME-NO
               PERFORM ADDRESS-OF-A-NAME
               ADD X-ADD(I) TO AT-1
               MOVE X-SECTION(I) TO S
               IF X-KIND(I) = 1
                   COMPUTE AT-1 = AT-1 - S-AT(S) - X-AT(I) - 4
                         - X-REST(I) - J-BEFORE(X-JUMPS(I) + 1)
               END-IF
               IF X-KIND(I) = 3
                   MOVE AT-1 TO WIDE-N
                   MOVE WIDE-X TO SECTION-BYTES(S)(X-AT(I) + 1:8)
               ELSE
                   MOVE AT-1 TO WORD-N
                   MOVE WORD-X TO SECTION-BYTES(S)(X-AT(I) + 1:4)
               END-IF
           END-PERFORM.

      *----------------------------------------------------------------
      * The file
      *----------------------------------------------------------------
       WRITE-THE-FILE.
           PERFORM MAKE-THE-HEAD
           CALL "write" USING BY VALUE 1 BY REFERENCE HEAD-X
                BY VALUE 344 RETURNING GOT
           MOVE 344 TO FILE-AT
           MOVE 4096 TO N
           PERFORM FILL-THE-FILE
           PERFORM WRITE-THE-CODE
           IF S-SIZE(2) > 0
               MOVE S-FILE(2) TO N
               PERFORM FILL-THE-FILE
               MOVE 2 TO S
               PERFORM WRITE-A-SECTION
           END-IF
           IF S-SIZE(3) > 0
               MOVE S-FILE(3) TO N
               PERFORM FILL-THE-FILE
               MOVE 3 TO S
               PERFORM WRITE-A-SECTION
           END-IF.

      * Zeros up to place N
       FILL-THE-FILE.
           PERFORM UNTIL FILE-AT >= N
               COMPUTE LEFT-OVER = N - FILE-AT
               IF LEFT-OVER > 4096
                   MOVE 4096 TO LEFT-OVER
               END-IF
               CALL "write" USING BY VALUE 1 BY REFERENCE NO-BYTES
                    BY VALUE LEFT-OVER RETURNING GOT
               IF GOT < 1
                   PERFORM CANT-WRITE
               END-IF
               ADD GOT TO FILE-AT
           END-PERFORM.

       CANT-WRITE.
           MOVE "the output can't be written" TO WHY
           PERFORM GIVE-UP.

       WRITE-A-SECTION.
           MOVE 0 TO A
           MOVE S-LEN(S) TO B
           PERFORM WRITE-A-PIECE.

      * The bytes of section S from A up to B, both counted from 0
       WRITE-A-PIECE.
           PERFORM UNTIL A >= B
               COMPUTE LEFT-OVER = B - A
               CALL "write" USING BY VALUE 1
                    BY REFERENCE SECTION-BYTES(S)(A + 1:1)
                    BY VALUE LEFT-OVER RETURNING GOT
               IF GOT < 1
                   PERFORM CANT-WRITE
               END-IF
               ADD GOT TO A FILE-AT
           END-PERFORM.

      * The code, with its jumps where they belong: moved up in its
      * own room, from the end, and then written at once
       WRITE-THE-CODE.
           IF S-SIZE(1) > MOST-BYTES
               MOVE "the program is too big" TO WHY
               PERFORM GIVE-UP
           END-IF
           MOVE S-LEN(1) TO B
           MOVE S-SIZE(1) TO H
           PERFORM VARYING K FROM JUMPS-N BY -1 UNTIL K < 1
               COMPUTE N = B - J-AT(K)
               PERFORM MOVE-A-PIECE-UP
               MOVE J-AT(K) TO B
               PERFORM MAKE-THE-JUMP
               SUBTRACT INS-LEN FROM H
               MOVE INS(1:INS-LEN)
                 TO SECTION-BYTES(1)(H + 1:INS-LEN)
           END-PERFORM
           MOVE 1 TO S
           MOVE S-SIZE(1) TO S-LEN(1)
           PERFORM WRITE-A-SECTION.

      * The N bytes that end at B go where they end at H. Eight at a
      * time from the end, for the two places may overlap.
       MOVE-A-PIECE-UP.
           PERFORM UNTIL N < 8
               SUBTRACT 8 FROM B H N
               MOVE SECTION-BYTES(1)(B + 1:8) TO WIDE-X
               MOVE WIDE-X TO SECTION-BYTES(1)(H + 1:8)
           END-PERFORM
           PERFORM UNTIL N < 1
               SUBTRACT 1 FROM B H N
               MOVE SECTION-BYTES(1)(B + 1:1) TO LETTER
               MOVE LETTER TO SECTION-BYTES(1)(H + 1:1)
           END-PERFORM.

       MAKE-THE-JUMP.
           PERFORM HOW-FAR-IT-GOES
           MOVE 0 TO INS-LEN
           MOVE FAR TO WORD-N
           EVALUATE J-SIZE(K)
               WHEN 2
                   MOVE J-CODE(K) TO BYTE-N
                   PERFORM ADD-A-BYTE
                   MOVE WORD-X(1:1) TO BYTE-X
                   PERFORM ADD-A-BYTE
               WHEN 5
                   MOVE 233 TO BYTE-N
                   PERFORM ADD-A-BYTE
                   PERFORM ADD-A-WORD
               WHEN OTHER
                   MOVE 15 TO BYTE-N
                   PERFORM ADD-A-BYTE
                   COMPUTE BYTE-N = J-CODE(K) + 16
                   PERFORM ADD-A-BYTE
                   PERFORM ADD-A-WORD
           END-EVALUATE.

       MAKE-THE-HEAD.
           MOVE LOW-VALUES TO HEAD-X
           MOVE X"7F454C46020101" TO HEAD-X(1:7)
      *    a program, for x86-64, version 1
           MOVE X"02003E0001000000" TO HEAD-X(17:8)
           MOVE 0 TO NAME-NO
           PERFORM VARYING K FROM 1 BY 1 UNTIL K > NAMES-N
               IF N-LEN(K) = 6
                   IF SRC(N-FROM(K):6) = "_start"
                       MOVE K TO NAME-NO
                   END-IF
               END-IF
           END-PERFORM
           IF NAME-NO = 0
               MOVE S-AT(1) TO AT-1
           ELSE
               PERFORM ADDRESS-OF-A-NAME
           END-IF
           MOVE AT-1 TO WIDE-N
           MOVE WIDE-X TO HEAD-X(25:8)
      *    the notes begin at 64, and are five of 56 bytes
           MOVE X"40" TO HEAD-X(33:1)
           MOVE X"400038000500400000000000" TO HEAD-X(53:12)
           MOVE 65 TO H
      *    flags: 4 to read, 1 to run, 2 to write
           MOVE 4 TO LOAD-FLAGS
           MOVE 0 TO LOAD-FROM
           MOVE 4194304 TO LOAD-AT
           MOVE 344 TO LOAD-FILE LOAD-ROOM
           PERFORM ADD-A-NOTE
           MOVE 5 TO LOAD-FLAGS
           MOVE 1 TO K
           PERFORM NOTE-A-SECTION
           MOVE 4 TO LOAD-FLAGS
           MOVE 2 TO K
           PERFORM NOTE-A-SECTION
           MOVE 6 TO LOAD-FLAGS
           MOVE 3 TO K
           IF S-SIZE(3) = 0
               MOVE 4 TO K
           END-IF
           COMPUTE LOAD-ROOM = S-AT(4) + S-SIZE(4) - S-AT(K)
           MOVE S-AT(K) TO LOAD-AT
           MOVE S-FILE(3) TO LOAD-FROM
           IF S-SIZE(3) = 0
               COMPUTE LOAD-FROM = FUNCTION MOD(S-AT(4), 4096)
           END-IF
           MOVE S-SIZE(3) TO LOAD-FILE
           PERFORM ADD-A-NOTE
      *    GNU_STACK: the stack is not for running
           MOVE X"51E5746406000000" TO HEAD-X(H:8)
           MOVE X"10" TO HEAD-X(H + 48:1).

       NOTE-A-SECTION.
           MOVE S-AT(K) TO LOAD-AT
           MOVE S-FILE(K) TO LOAD-FROM
           MOVE S-SIZE(K) TO LOAD-FILE LOAD-ROOM
           PERFORM ADD-A-NOTE.

       ADD-A-NOTE.
           MOVE 1 TO WORD-N
           MOVE WORD-X TO HEAD-X(H:4)
           MOVE LOAD-FLAGS TO WORD-N
           MOVE WORD-X TO HEAD-X(H + 4:4)
           MOVE LOAD-FROM TO WIDE-N
           MOVE WIDE-X TO HEAD-X(H + 8:8)
           MOVE LOAD-AT TO WIDE-N
           MOVE WIDE-X TO HEAD-X(H + 16:8)
           MOVE WIDE-X TO HEAD-X(H + 24:8)
           MOVE LOAD-FILE TO WIDE-N
           MOVE WIDE-X TO HEAD-X(H + 32:8)
           MOVE LOAD-ROOM TO WIDE-N
           MOVE WIDE-X TO HEAD-X(H + 40:8)
           MOVE 4096 TO WIDE-N
           MOVE WIDE-X TO HEAD-X(H + 48:8)
           ADD 56 TO H.

      *----------------------------------------------------------------
      * The listing: L line address length, and N address name
      *----------------------------------------------------------------
       WRITE-THE-LISTING.
           OPEN OUTPUT LISTING
           PERFORM VARYING I FROM 1 BY 1 UNTIL I > LINES-N
               MOVE L-SECTION(I) TO S
               COMPUTE AT-1 = S-AT(S) + L-AT(I)
               IF S = 1
                   ADD J-BEFORE(L-JUMPS(I) + 1) TO AT-1
               END-IF
               MOVE L-LEN(I) TO N
               IF L-JUMP(I) > 0
                   ADD J-SIZE(L-JUMP(I)) TO N
               END-IF
               MOVE L-LINE(I) TO OUT-1
               MOVE AT-1 TO OUT-2
               MOVE N TO OUT-3
               MOVE SPACES TO LISTING-LINE
               STRING "L" OUT-1 OUT-2 OUT-3 DELIMITED BY SIZE
                      INTO LISTING-LINE
               WRITE LISTING-LINE
           END-PERFORM
           PERFORM VARYING I FROM 1 BY 1 UNTIL I > NAMES-N
               IF N-LEN(I) > 0 AND N-SECTION(I) > 0
                  AND N-SECTION(I) < 5
                   MOVE I TO NAME-NO
                   PERFORM ADDRESS-OF-A-NAME
                   MOVE AT-1 TO OUT-2
                   MOVE N-LEN(I) TO T
                   IF T > 150
                       MOVE 150 TO T
                   END-IF
                   MOVE SRC(N-FROM(I):T) TO OUT-NAME
                   MOVE SPACES TO LISTING-LINE
                   STRING "N" OUT-2 " " OUT-NAME DELIMITED BY SIZE
                          INTO LISTING-LINE
                   WRITE LISTING-LINE
               END-IF
           END-PERFORM
           CLOSE LISTING.
