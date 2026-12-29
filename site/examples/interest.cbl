       IDENTIFICATION DIVISION.
       PROGRAM-ID. INTEREST.
      * What COBOL is for: money, in packed decimal, to the penny.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01 BALANCE-GROUP.
          05 BALANCE              PIC S9(9)V99 COMP-3 VALUE 1250.00.
          05 RATE                 PIC S9V9(4) COMP-3 VALUE 0.0425.
          05 EARNED               PIC S9(9)V99 COMP-3.
       01 BALANCE-BYTES REDEFINES BALANCE-GROUP PIC X(15).
       01 THE-YEAR                PIC 9(4) VALUE 2026.
       01 PAY-IN                  PIC S9(5)V99 COMP-3 VALUE 600.00.
       01 REPORT-LINE.
          05 R-YEAR               PIC 9(4).
          05 FILLER               PIC X(2) VALUE SPACES.
          05 R-EARNED             PIC $$,$$9.99.
          05 FILLER               PIC X(2) VALUE SPACES.
          05 R-BALANCE            PIC $$$,$$9.99.
       PROCEDURE DIVISION.
       MAIN-LINE.
           DISPLAY "YEAR   INTEREST     BALANCE"
           PERFORM ONE-YEAR 12 TIMES
           STOP RUN.

       ONE-YEAR.
           COMPUTE EARNED ROUNDED = BALANCE * RATE
           ADD EARNED PAY-IN TO BALANCE
           MOVE THE-YEAR TO R-YEAR
           MOVE EARNED TO R-EARNED
           MOVE BALANCE TO R-BALANCE
           DISPLAY REPORT-LINE
           ADD 1 TO THE-YEAR.
