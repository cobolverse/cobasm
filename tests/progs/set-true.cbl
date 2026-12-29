       IDENTIFICATION DIVISION.
       PROGRAM-ID. SETTRUE.
      * An item kept in a register while the loop runs has to be
      * written back when SET ... TO TRUE changed it.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01 I BINARY-LONG VALUE 0.
       01 STATE BINARY-LONG VALUE 0.
          88 READY VALUE 7.
          88 BUSY VALUE 3.
       01 N PIC 9(4) VALUE 0.
          88 FULL VALUE 1234.
       PROCEDURE DIVISION.
           PERFORM UNTIL I > 4
              ADD 1 TO I
              IF I = 2 SET BUSY TO TRUE END-IF
              IF I = 4 SET READY TO TRUE SET FULL TO TRUE END-IF
           END-PERFORM.
           DISPLAY STATE " " N.
           IF READY DISPLAY "READY". IF FULL DISPLAY "FULL".
           STOP RUN.
