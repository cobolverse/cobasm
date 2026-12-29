       IDENTIFICATION DIVISION.
       PROGRAM-ID. HELLO.
      * The smallest one. Step through it, one instruction at a time.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01 WHO                     PIC X(8) VALUE "world".
       01 TIMES-SAID              PIC 9(2) VALUE 0.
       PROCEDURE DIVISION.
       MAIN-LINE.
           PERFORM SAY-IT 3 TIMES
           MOVE "machine" TO WHO
           PERFORM SAY-IT
           STOP RUN.

       SAY-IT.
           ADD 1 TO TIMES-SAID
           DISPLAY TIMES-SAID " Hello, " WHO.
