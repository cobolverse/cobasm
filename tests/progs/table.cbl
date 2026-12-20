      * OCCURS, REDEFINES, INSPECT CONVERTING, a small sort, hex
      * literals and constants
       IDENTIFICATION DIVISION.
       PROGRAM-ID. TABLE.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01 NAMES-DATA.
          05 FILLER PIC X(6) VALUE "pear".
          05 FILLER PIC X(6) VALUE "apple".
          05 FILLER PIC X(6) VALUE "fig".
          05 FILLER PIC X(6) VALUE "banana".
          05 FILLER PIC X(6) VALUE "cherry".
       01 NAMES REDEFINES NAMES-DATA.
          05 NM             PIC X(6) OCCURS 5.
       01 TMP               PIC X(6).
       01 I                 BINARY-LONG.
       01 J                 BINARY-LONG.
       01 K-COUNT           BINARY-LONG VALUE 5.
       01 WORD              PIC X(12) VALUE "Hello World!".
       01 HX                PIC X(4) VALUE X"41424344".
       01 NUM-GRP.
          05 NUM-BYTES      PIC X(4).
       01 NUM-INT REDEFINES NUM-GRP BINARY-LONG.
       01 PAIRS.
          05 PR OCCURS 3.
             10 PK           BINARY-CHAR UNSIGNED.
             10 PV           PIC X(3).
       PROCEDURE DIVISION.
           PERFORM VARYING I FROM 2 BY 1 UNTIL I > K-COUNT
               MOVE NM(I) TO TMP
               MOVE I TO J
               PERFORM UNTIL J < 2 OR NM(J - 1) <= TMP
                   MOVE NM(J - 1) TO NM(J)
                   SUBTRACT 1 FROM J
               END-PERFORM
               MOVE TMP TO NM(J)
           END-PERFORM
           PERFORM VARYING I FROM 1 BY 1 UNTIL I > K-COUNT
               DISPLAY I " " NM(I)
           END-PERFORM
           DISPLAY NAMES-DATA
           INSPECT WORD CONVERTING "abcdefghijklmnopqrstuvwxyz"
                                TO "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
           DISPLAY WORD
           INSPECT WORD(1:5) CONVERTING "LO" TO "lo"
           DISPLAY WORD
           DISPLAY HX
           MOVE X"01000000" TO NUM-BYTES
           DISPLAY NUM-INT
           MOVE 258 TO NUM-INT
           IF NUM-BYTES = X"02010000" DISPLAY "little endian" END-IF
           PERFORM VARYING I FROM 1 BY 1 UNTIL I > 3
               COMPUTE PK(I) = I + 64
               MOVE "abc" TO PV(I)
               MOVE "Z" TO PV(I)(I:1)
           END-PERFORM
           DISPLAY PAIRS
           STOP RUN.
