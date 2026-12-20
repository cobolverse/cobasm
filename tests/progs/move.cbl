      * MOVE: padding, truncation, reference modification, groups,
      * figurative constants, numbers between binary sizes
       IDENTIFICATION DIVISION.
       PROGRAM-ID. MOVES.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01 A               PIC X(10) VALUE "abcdefghij".
       01 B               PIC X(4).
       01 C               PIC X(20).
       01 N               BINARY-LONG VALUE 3.
       01 L               BINARY-LONG VALUE 5.
       01 G.
          05 G1           PIC X(3) VALUE "ONE".
          05 G2           PIC X(3) VALUE "TWO".
          05 GN           BINARY-SHORT VALUE 7.
       01 H               PIC X(8).
       01 BIG             PIC X(300).
       01 BIG2            PIC X(300).
       01 S1              BINARY-CHAR.
       01 S2              BINARY-SHORT.
       01 S4              BINARY-LONG.
       01 S8              BINARY-DOUBLE.
       01 U1              BINARY-CHAR UNSIGNED.
       01 U4              BINARY-LONG UNSIGNED.
       01 C5              PIC S9(4) COMP-5 VALUE -12.
       01 C6              PIC 9(9) COMP-5 VALUE 123456.
       PROCEDURE DIVISION.
           MOVE A TO B
           DISPLAY "[" B "]"
           MOVE "xy" TO C
           DISPLAY "[" C "]"
           MOVE A(N:4) TO C
           DISPLAY "[" C "]"
           MOVE A(N:L) TO C(2:L)
           DISPLAY "[" C "]"
           MOVE A(7:) TO B
           DISPLAY "[" B "]"
           MOVE SPACES TO C
           MOVE A(N:) TO C(N:)
           DISPLAY "[" C "]"
           MOVE ALL "ab" TO C
           DISPLAY "[" C "]"
           MOVE ZERO TO C
           DISPLAY "[" C "]"
           MOVE HIGH-VALUE TO B
           MOVE LOW-VALUE TO B(2:2)
           MOVE B TO H
           MOVE G TO C
           DISPLAY "[" G1 "][" G2 "]" GN
           MOVE "ZZZZ" TO G
           DISPLAY "[" G1 "][" G2 "]"
           MOVE ALL "-" TO BIG
           MOVE "end" TO BIG(298:3)
           MOVE BIG TO BIG2
           DISPLAY BIG2(1:5) BIG2(296:5)
           MOVE "q" TO BIG2
           DISPLAY "[" BIG2(1:3) "]"
           MOVE 300 TO L
           MOVE BIG TO BIG2(1:L)
           DISPLAY BIG2(299:2)
           MOVE 0 TO L
           MOVE A TO C(1:L)
           MOVE -1 TO S1
           MOVE S1 TO S2
           MOVE S2 TO S4
           MOVE S4 TO S8
           DISPLAY S1 " " S2 " " S4 " " S8
           MOVE S1 TO U1
           MOVE S4 TO U4
           DISPLAY U1 " " U4
           MOVE U1 TO S4
           MOVE U4 TO S8
           DISPLAY S4 " " S8
           MOVE 1000 TO S1
           DISPLAY S1
           MOVE 5000000000 TO S8
           DISPLAY S8
           DISPLAY C5 " " C6
           MOVE C5 TO C6
           DISPLAY C6
           STOP RUN.
